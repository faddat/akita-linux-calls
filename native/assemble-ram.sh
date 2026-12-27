#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
# Build a separate firmware-free lab and its own NCM identity, offline.
set -euo pipefail
umask 077
[[ $# == 4 && $EUID != 0 && $(uname -m) == aarch64 && $(uname -s) == Linux ]] || {
  echo 'Usage on the Linux ARM64 builder: native/assemble-ram.sh DEVICE MANJARO BUILD FRESH_DIR' >&2
  exit 2
}
device=$1
shift
src=$(dirname "$(realpath "$0")")
build=$(realpath "$2")
k=$build/kernel-out
release=$k/include/config/kernel.release
case "$device:$(cat "$release")" in
  komodo:7.3.0-rc6-komodo-ram-03014b76|komodo:7.3.0-rc6-komodo-ram-stage1-03014b76) soc=zumapro ;;
  husky:7.3.0-rc6-husky-ram-03014b76) soc=zuma ;;
  *) echo 'Unsupported model or kernel profile.' >&2; exit 1 ;;
esac
name="$soc-$device.dtb"
dtb=$k/arch/arm64/boot/dts/exynos/google/$name
[[ $(fdtget -ts "$dtb" / compatible) == "google,$soc-$device google,$soc" ]]
grep -Fxq '# CONFIG_SCSI_UFSHCD is not set' "$k/.config"
grep -Fxq 'CONFIG_USB_CONFIGFS_NCM=y' "$k/.config"
if grep -Eq '^CONFIG_(PCIE_GS201_CP|EXYNOS_MODEM_IF|TRUSTY|GOOGLE_GSA|CHARGER_MAX77759|CHARGER_MAX77779)=[ym]$' "$k/.config"; then
  echo 'Unsupported RAM kernel configuration' >&2
  exit 1
fi
# The lab builder validates inherited AKITA_IROH_BINARY and AKITA_IROH_SHA256
# together. The board and lab share that exact packed root.
"$src/assemble-lab.sh" "$1" "$build" "$3"
out=$(realpath "$3")
mkdir -m 700 "$out/board"
board=$out/board
ln "$out/lab/Image" "$board/Image"
ln "$out/lab/root.sqfs" "$board/root.sqfs"
install -m 600 "$dtb" "$board/$name"
ssh-keygen -q -t ed25519 -N '' -C "$device-private-board" -f "$board/client"
"$src/build-initramfs.sh" "$board/root.sqfs" "$release" "$out/$device" "$board/client.pub"
install -m 600 "$out/$device/"{host.pub,initramfs.cpio.lz4} "$board/"
(cd "$board" && sha256sum Image "$name" root.sqfs client client.pub host.pub initramfs.cpio.lz4 > SHA256SUMS)
python3 "$src/board_check.py" --device "$device" "$board"
