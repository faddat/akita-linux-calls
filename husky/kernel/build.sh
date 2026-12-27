#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
# Build a kernel, two Husky DTBs and a raw MP selector in an isolated Linux VM.
set -euo pipefail
umask 077
[[ $# == 1 && $EUID != 0 && $(uname -sm) == "Linux aarch64" ]] || {
  echo "Usage on an unprivileged ARM64 Linux builder: $0 NEW_BUILD_DIR" >&2
  exit 2
}
here=$(dirname "$(realpath "$0")")
jobs=${JOBS:-5}
[[ $jobs =~ ^[1-5]$ ]] || { echo "Choose one through five jobs" >&2; exit 2; }
[[ -z ${INPUTS:-} || $INPUTS == /* ]] || { echo "INPUTS must be an absolute path" >&2; exit 2; }
mkdir -m 700 -- "$1"
cd -- "$1"
build=$PWD
src=$build/linux
out=$build/kernel-out
mkdir "$src" "$out" "$build/tmp"
export TMPDIR=$build/tmp ARCH=arm64 LLVM=1 KBUILD_BUILD_USER=husky KBUILD_BUILD_HOST=offline
export KBUILD_BUILD_VERSION=1 KBUILD_BUILD_TIMESTAMP="2026-12-27 00:00:00 +0000" KCONFIG_NOTIMESTAMP=1
export PATH="$PATH:/usr/sbin:/sbin"

kernel=03014b76eb5179e5058bca601d03c3125556d1b6
mobile=a82ee83a248784fe6cb8bd1c4b726eae1473d6e9
raw=https://raw.githubusercontent.com/omamobile/omamobile/$mobile

fetch() {
  local name=$1 digest=$2 url=$3
  if [[ -n ${INPUTS:-} ]]; then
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
  "$raw/kernel/configs/omamobile.config"
fetch kernel.config d4745bc6230fda93ac1b313b13a09e598e3e57c3d951d28d44f8e8522b3e90ee \
  "$raw/device/husky/kernel.config"
fetch husky-m1-overlay.dts 67ff87dade6474f8deb8e359db6011a0cbabbceefdfd1964bb22b118528167d3 \
  "$raw/device/husky/husky-m1-overlay.dts"
tar -xf "linux-$kernel.tar.gz" --strip-components=1 -C "$src"
cp "$here/../../native/ram.config" "$here/husky.config" .

kernel_make() { make -C "$src" O="$out" -j"$jobs" "$@"; }
kernel_make defconfig
"$src/scripts/kconfig/merge_config.sh" -Q -m -O "$out" "$out/.config" \
  omamobile.config kernel.config ram.config husky.config
kernel_make olddefconfig
python3 -B - "$here" "$out/.config" <<'PY'
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from check import check_config
check_config(Path(sys.argv[2]).read_bytes())
PY
kernel_make scripts_dtc
"$here/build-dtb.sh" "$src" "$build"
kernel_make Image.gz modules
kernel_make INSTALL_MOD_PATH="$build/modules" INSTALL_MOD_STRIP=1 modules_install
installed=$build/modules/lib/modules/7.3.0-rc6-husky-ram-03014b76
# Keep the workspace private and make the installed modules readable inside the root.
find "$installed" -type d -exec chmod 755 {} +
find "$installed" -type f -exec chmod 644 {} +
python3 "$here/check.py" --build "$build" | tee report.json
python3 -B "$here/test-artifacts.py" "$out/arch/arm64/boot/dts/exynos/google/zuma-husky.dtb" \
  "$build/husky-m1-overlay.dtbo" "$out/arch/arm64/boot/Image" \
  --hk3 "$out/arch/arm64/boot/dts/exynos/google/zuma-husky-hk3.dtb"
