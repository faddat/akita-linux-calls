#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
# Compile the minimal tree, a separate display candidate and an empty selector.
set -euo pipefail
[[ $# == 2 ]] || { echo "Usage: $0 LINUX_SOURCE BUILD_DIR" >&2; exit 2; }
here=$(dirname "$(realpath "$0")")
linux=$(realpath "$1")
cd "$(realpath "$2")"
out=$PWD/kernel-out
dtc=$out/scripts/dtc/dtc
board=arch/arm64/boot/dts/exynos/google
mkdir -p "$out/$board"
printf '%s  %s\n' \
  0aa623cb725999f4667bdf4d628c6bc368f11d94dbf397e8ba7d283b614af45a "$linux/$board/zuma-husky.dts" \
  67ff87dade6474f8deb8e359db6011a0cbabbceefdfd1964bb22b118528167d3 husky-m1-overlay.dts | sha256sum -c -
compile_tree() {
  local name=$1
  shift
  clang -E -nostdinc -I "$linux/scripts/dtc/include-prefixes" -I "$linux/$board" \
    -undef -D__DTS__ "$@" -x assembler-with-cpp "$here/ram.dts" -o "$name.pre.dts"
  "$dtc" -@ -I dts -O dtb -b 0 -Wno-unique_unit_address -Wno-unit_address_vs_reg \
    -Wno-avoid_unnecessary_addr_size -Wno-alias_paths -Wno-interrupt_map -Wno-simple_bus_reg \
    -o "$out/$board/$name.dtb" "$name.pre.dts"
}
compile_tree zuma-husky
compile_tree zuma-husky-hk3 -DHUSKY_HK3
"$dtc" -@ -I dts -O dtb -b 0 -o husky-m1-overlay.dtbo husky-m1-overlay.dts
