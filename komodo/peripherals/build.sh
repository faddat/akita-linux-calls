#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
# Native ARM64 Linux build. All generated files stay in a fresh build directory.
set -euo pipefail
umask 077
[[ $# == 2 && $1 == --stage1 && $EUID != 0 && $(uname -sm) == "Linux aarch64" ]] || {
  echo "Usage on the unprivileged ARM64 Linux builder: $0 --stage1 NEW_BUILD_DIR" >&2
  exit 2
}
here=$(dirname "$(realpath "$0")")
jobs=${JOBS:-5}
[[ $jobs =~ ^[1-5]$ ]] || { echo "Choose 1 through 5 build jobs" >&2; exit 2; }
shift
mkdir -m 700 -- "$1"
cd -- "$1"
build=$PWD
src=$build/linux
out=$build/kernel-out
mkdir "$src" "$out" "$build/tmp"
export TMPDIR=$build/tmp ARCH=arm64 LLVM=1 KBUILD_BUILD_USER=komodo KBUILD_BUILD_HOST=offline
export KBUILD_BUILD_TIMESTAMP="2026-12-27 00:00:00 +0000" KCONFIG_NOTIMESTAMP=1
export PATH="$PATH:/usr/sbin:/sbin"

kernel=03014b76eb5179e5058bca601d03c3125556d1b6
common=a82ee83a248784fe6cb8bd1c4b726eae1473d6e9
board=497a8b8cd95ab4824f6499c0aebe1ca2aaa5b8f4
mobile=743ee76fc0cff73cf52e1d38866fbd407768ec11
raw=https://raw.githubusercontent.com

fetch() {
  local name=$1 digest=$2 url=$3
  if [[ -n ${INPUTS:-} ]]; then
    [[ $INPUTS == /* ]] || { echo "INPUTS must be an absolute path" >&2; exit 2; }
    cp -- "$INPUTS/$name" "$name.part"
  else
    curl --fail --location --proto '=https' --proto-redir '=https' --retry 3 -o "$name.part" "$url"
  fi
  printf '%s  %s\n' "$digest" "$name.part" | sha256sum -c -
  mv -- "$name.part" "$name"
}

fetch "linux-$kernel.tar.gz" 30996f53a04af0dca9f90a74c7bc95ba992caec6d3dd7d1363a201c31db6d703 \
  "https://codeload.github.com/omamobile/linux-omamobile/tar.gz/$kernel"
fetch omamobile.config 68296920ce0b2c5a9bfca2aa1c61315bb1886783a0d89237821cd7edff1eece6 \
  "$raw/omamobile/omamobile/$common/kernel/configs/omamobile.config"
fetch zumapro-komodo.dts 0749520a5b9ab5208fda0c0b8a6a8ee67a3c5bdefe594ab06442d1c1fb8bf0ae \
  "$raw/marksikorsky/linux-omamobile/$board/arch/arm64/boot/dts/exynos/google/zumapro-komodo.dts"
fetch stage-km4.c 907e834ef9a0546e3e9c54a36c52fb5aaed35220d93edf4982dc3b250e4ba91c \
  "$raw/oscarluke/linux-omarchy-mobile/59328a18af4ed26e084dc8b32138d14a173b7e0d/drivers/gpu/drm/google/gs-decon.c"
fetch komodo-m1-overlay.dts f8d4c178a4b13267e2ecbb203261872dbe9d188713ac94be5baac5a986176c05 \
  "$raw/oscarluke/omarchy-mobile/$mobile/device/komodo/komodo-m1-overlay.dts"
tar -xf "linux-$kernel.tar.gz" --strip-components=1 -C "$src"
cp "$here/../../native/ram.config" "$here/../kernel/komodo.config" "$here/stage1.config" .
python3 -B "$here/display.py" "$src" "$build"

kernel_make() { make -C "$src" O="$out" -j"$jobs" "$@"; }
kernel_make defconfig
"$src/scripts/kconfig/merge_config.sh" -Q -m -O "$out" "$out/.config" \
  omamobile.config ram.config komodo.config stage1.config
kernel_make olddefconfig
if grep -E '^CONFIG_(SCSI_UFS.*|PHY_.*_UFS|GS201_AOC.*|EXYNOS_MODEM_IF|PCIE_GS201_CP|TRUSTY|GOOGLE_GSA|CHARGER_MAX77759|CHARGER_MAX77779)=[ym]$' "$out/.config"; then
  echo "Unexpected hardware in the Komodo RAM kernel" >&2
  exit 1
fi
grep -Fxq CONFIG_DRM_GS_DECON=y "$out/.config"
kernel_make "CFLAGS_gs-decon.o=-ivfsoverlay $build/display.json" Image.gz modules
grep -aFq "Komodo requires gs_decon.stage=1" "$out/arch/arm64/boot/Image"
"$here/build-dtb.sh" "$src" "$build"
kernel_make INSTALL_MOD_PATH="$build/modules" INSTALL_MOD_STRIP=1 modules_install
installed=$build/modules/lib/modules/7.3.0-rc6-komodo-ram-stage1-03014b76
# pack-root.sh preserves source permissions. Leave the parent build area private.
find "$installed" -type d -exec chmod 755 {} +
find "$installed" -type f -exec chmod 644 {} +
python3 -B "$here/check.py" --build "$build" | tee report.json
