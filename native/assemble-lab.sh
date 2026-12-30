#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
# Assemble a private two-guest laboratory in a disposable ARM64 Linux builder.
set -euo pipefail
umask 077
if [[ ( $# != 3 && $# != 6 && $# != 8 ) || $EUID -eq 0 || $(uname -m) != aarch64 || $(uname -s) != Linux ]]; then
  echo "Run as an unprivileged Linux ARM64 user with sudo: $0 MANJARO KERNEL_BUILD FRESH_DIR [--owner-firmware WIFI_DIR BLUETOOTH_DIR [--regdb VERIFIED_DIR]]" >&2
  exit 1
fi
src=$(dirname "$(realpath "$0")")
# Validate before creating the stage. Forward only the chosen build inputs.
apps=(-u AKITA_DESKTOP -u AKITA_CHAT_BINARY -u AKITA_CHAT_SHA256 -u AKITA_SAMPLE_DIR)
if [[ ${AKITA_DESKTOP:-} == apps ]]; then
  python3 -I -B "$src/apps/payload.py" --check
  apps+=("AKITA_DESKTOP=apps")
  if [[ ${AKITA_CHAT_BINARY+x} ]]; then
    apps+=("AKITA_CHAT_BINARY=$AKITA_CHAT_BINARY" "AKITA_CHAT_SHA256=$AKITA_CHAT_SHA256")
  fi
  if [[ ${AKITA_SAMPLE_DIR+x} ]]; then apps+=("AKITA_SAMPLE_DIR=$AKITA_SAMPLE_DIR"); fi
elif [[ ${AKITA_DESKTOP:-} || ${AKITA_CHAT_BINARY+x} || ${AKITA_CHAT_SHA256+x} || ${AKITA_SAMPLE_DIR+x} ]]; then
  echo 'Set AKITA_DESKTOP=apps for chat or media.' >&2
  exit 1
fi
iroh=(-u AKITA_IROH_BINARY -u AKITA_IROH_SHA256)
if [[ ${AKITA_IROH_BINARY+x} || ${AKITA_IROH_SHA256+x} ]]; then
  python3 -I "$src/stage-iroh.py" --check
  iroh+=("AKITA_IROH_BINARY=$AKITA_IROH_BINARY" "AKITA_IROH_SHA256=$AKITA_IROH_SHA256")
fi
base=$(realpath "$1")
build=$(realpath "$2")
out=$(realpath -m "$3")
k=$build/kernel-out
release=$k/include/config/kernel.release
test -s "$k/arch/arm64/boot/Image"
test -s "$release"
firmware=()
if [[ $# == 6 || $# == 8 ]]; then
  [[ $4 == --owner-firmware ]]
  firmware=("$(realpath "$5")" "$(realpath "$6")")
  dtb="$k/arch/arm64/boot/dts/exynos/google/zuma-akita.dtb"
  [[ $(fdtget -t s "$dtb" / compatible) == "google,zuma-akita "* ]]
  grep -Fxq '# CONFIG_SCSI_UFSHCD is not set' "$k/.config"
  grep -Fxq '# CONFIG_PCIE_GS201_CP is not set' "$k/.config"
  if grep -Eq '^CONFIG_(EXYNOS_MODEM_IF|TRUSTY|GOOGLE_GSA|CHARGER_MAX77759|CHARGER_MAX77779)=[ym]$' "$k/.config"; then
    echo 'Rejecting a different modem, audio processor or charger configuration.' >&2
    exit 1
  fi
  if [[ $# == 8 ]]; then
    [[ $7 == --regdb && -d $8 && ! -L $8 ]]
    grep -Fxq 'CONFIG_CFG80211_REQUIRE_SIGNED_REGDB=y' "$k/.config"
    grep -Fxq 'CONFIG_CFG80211_USE_KERNEL_REGDB_KEYS=y' "$k/.config"
    firmware+=("$(realpath "$8")")
  fi
  echo 'Owner firmware selected. All generated files must stay private.'
fi
test -s "$build/modules/lib/modules/$(cat "$release")/modules.dep"
[[ $base != / && $out != "$base"/* && ! -e $out && ! -L $3 ]]
mkdir -m 700 "$out"
lab=$out/lab
mkdir -m 700 "$lab"
sudo env "${apps[@]}" "$src/stage-root.sh" "$base" "$out/stage" "${firmware[@]}"
sudo env "${iroh[@]}" JOBS="${JOBS:-2}" "$src/pack-root.sh" "$out/stage" "$build" "$lab/root.sqfs"
sudo chown "$(id -u):$(id -g)" "$lab/root.sqfs"
chmod 600 "$lab/root.sqfs"
install -m 600 "$k/arch/arm64/boot/Image" "$lab/Image"
ssh-keygen -q -t ed25519 -N '' -C akita-local-lab -f "$lab/client"
for guest in one two; do
  "$src/build-initramfs.sh" "$lab/root.sqfs" "$release" "$out/$guest" "$lab/client.pub"
  mkdir "$lab/$guest"
  install -m 600 "$out/$guest/"{host.pub,initramfs.cpio.lz4} "$lab/$guest/"
done
if [[ $# == 6 || $# == 8 ]]; then
  # The board identity is different from both QEMU identities. This leaves
  # isolated build inputs for offline packaging only, never a flash bundle.
  device=$out/board
  mkdir "$device"
  ln "$lab/root.sqfs" "$device/root.sqfs"
  ln "$lab/Image" "$device/Image"
  install -m 600 "$dtb" "$device/zuma-akita.dtb"
  ssh-keygen -q -t ed25519 -N '' -C akita-private-board -f "$device/client"
  "$src/build-initramfs.sh" "$device/root.sqfs" "$release" "$out/akita" "$device/client.pub"
  install -m 600 "$out/akita/"{host.pub,initramfs.cpio.lz4} "$device/"
  (cd "$device" && sha256sum Image zuma-akita.dtb root.sqfs client client.pub host.pub initramfs.cpio.lz4 > SHA256SUMS)
fi
cd "$lab"
sha256sum Image root.sqfs client client.pub {one,two}/{host.pub,initramfs.cpio.lz4} > SHA256SUMS
echo "Private lab built in $lab. Keep all keys and images local."
