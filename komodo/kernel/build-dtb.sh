#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
# Run after Kbuild has created the host dtc in the output tree.
set -euo pipefail
[[ $# = 2 ]] || { echo "usage: $0 LINUX_SOURCE BUILD_DIRECTORY" >&2; exit 2; }
here=$(dirname "$(realpath "$0")")
linux=$(realpath "$1")
cd "$(realpath "$2")"
out=$PWD/kernel-out
dtc=$out/scripts/dtc/dtc
board=arch/arm64/boot/dts/exynos/google
mkdir -p "$out/$board"
printf '%s  %s\n' \
    9caa6fc80fdd2752ed8fa62676cd50399a55aa275960ea3b9ba322900182c8ac zumapro-komodo.dts \
    f8d4c178a4b13267e2ecbb203261872dbe9d188713ac94be5baac5a986176c05 komodo-m1-overlay.dts | sha256sum -c -
clang -E -nostdinc -I "$linux/scripts/dtc/include-prefixes" -I "$PWD" -I "$linux/$board" \
   -undef -D__DTS__ -x assembler-with-cpp "$here/ram.dts" -o ram.pre.dts
"$dtc" -@ -I dts -O dtb -b 0 -Wno-unique_unit_address -Wno-unit_address_vs_reg \
   -Wno-avoid_unnecessary_addr_size -Wno-alias_paths -Wno-interrupt_map -Wno-simple_bus_reg \
   -o "$out/$board/zumapro-komodo.dtb" ram.pre.dts
"$dtc" -@ -I dts -O dtb -b 0 -o komodo-m1-overlay.dtbo komodo-m1-overlay.dts
