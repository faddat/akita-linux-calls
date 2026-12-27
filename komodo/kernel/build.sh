#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
# Native ARM64 Linux build. All generated files stay in a fresh build directory.
set -euo pipefail
umask 077
[[ $# == 1 && $EUID != 0 && $(uname -sm) == "Linux aarch64" ]] || {
  echo "Usage on the unprivileged ARM64 Linux builder: $0 NEW_BUILD_DIR" >&2
  exit 2
}
here=$(dirname "$(realpath "$0")")
jobs=${JOBS:-4}
[[ $jobs =~ ^[1-4]$ ]] || { echo "Choose 1 through 4 build jobs" >&2; exit 2; }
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
board=cfe66f268b1d5c21e55180869eb78db3bc82454d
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
fetch zumapro-komodo.dts 9caa6fc80fdd2752ed8fa62676cd50399a55aa275960ea3b9ba322900182c8ac \
  "$raw/oscarluke/linux-omarchy-mobile/$board/arch/arm64/boot/dts/exynos/google/zumapro-komodo.dts"
fetch komodo-m1-overlay.dts f8d4c178a4b13267e2ecbb203261872dbe9d188713ac94be5baac5a986176c05 \
  "$raw/oscarluke/omarchy-mobile/$mobile/device/komodo/komodo-m1-overlay.dts"
tar -xf "linux-$kernel.tar.gz" --strip-components=1 -C "$src"
cp "$here/../../native/ram.config" "$here/komodo.config" .

kernel_make() { make -C "$src" O="$out" -j"$jobs" "$@"; }
kernel_make defconfig
"$src/scripts/kconfig/merge_config.sh" -Q -m -O "$out" "$out/.config" \
  omamobile.config ram.config komodo.config
kernel_make olddefconfig
if grep -E '^CONFIG_(SCSI_UFS.*|PHY_.*_UFS|GS201_AOC.*|EXYNOS_MODEM_IF|PCIE_GS201_CP|TRUSTY|GOOGLE_GSA|CHARGER_MAX77759|CHARGER_MAX77779|DRM_GS_DECON)=[ym]$' "$out/.config"; then
  echo "Unexpected hardware in the Komodo RAM kernel" >&2
  exit 1
fi
kernel_make Image.gz modules
"$here/build-dtb.sh" "$src" "$build"
kernel_make INSTALL_MOD_PATH="$build/modules" INSTALL_MOD_STRIP=1 modules_install
installed=$build/modules/lib/modules/7.3.0-rc6-komodo-ram-03014b76
# pack-root.sh preserves source permissions. Leave the parent build area private.
find "$installed" -type d -exec chmod 755 {} +
find "$installed" -type f -exec chmod 644 {} +
python3 "$here/check.py" --build "$build" | tee report.json
