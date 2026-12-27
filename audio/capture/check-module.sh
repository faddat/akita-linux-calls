#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
# Rebuild the machine driver in disposable external-module scratch.
set -euo pipefail
if [[ $# != 2 ]]; then
  echo "usage: $0 PATCHED_KERNEL_SRC BUILT_KERNEL_OUT" >&2
  exit 2
fi
here=$(cd "$(dirname "$0")" && pwd)
src=$(cd "$1" && pwd)
out=$(cd "$2" && pwd)
alsa=drivers/soc/google/aoc/alsa
(
  cd "$src"
  sha256sum -c "$here/kernel-inputs.sha256"
)
for option in SND_DYNAMIC_MINORS=y SND_SOC=m GS201_AOC_ALSA=m; do
  grep -qx "CONFIG_$option" "$out/include/config/auto.conf" || {
    echo "Missing CONFIG_$option in generated kernel configuration" >&2
    exit 1
  }
done
if grep -Eq '^CONFIG_SOC_ZUMA=(y|m)$' "$out/include/config/auto.conf"; then
  echo "This check assumes the pinned GS201 ALSA service table" >&2
  exit 1
fi
grep -q $'\talloc_aoc_audio_service\tdrivers/soc/google/aoc/alsa/aoc_alsa_dev_util\t' "$out/Module.symvers"
(
  cd "$here/../.."
  python3 -B -m audio.capture.contract --kernel "$src"
)
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
mkdir -p "$tmp/$alsa"
cp "$src/$alsa/aoc_alsa_card.c" "$tmp/$alsa/"
patch --batch --fuzz=0 -d "$tmp" -p1 < "$here/akita-ep1-pcm.patch"
python3 "$here/probe.py" "$src" "$tmp/$alsa/aoc_alsa_card.c"
# Build just the changed module. Use the pinned tree's include paths and
# GS201 feature flags from the in-tree ALSA Makefile.
cat > "$tmp/$alsa/Makefile" <<MAKE
ccflags-y += -I$src/$alsa -I$src/$alsa/.. -DCONFIG_SOC_GS201=1
obj-m := aoc_alsa_dev.o
aoc_alsa_dev-y := aoc_alsa_card.o
MAKE
make -C "$out" M="$tmp/$alsa" ARCH=arm64 LLVM=1 -j1 modules
ko="$tmp/$alsa/aoc_alsa_dev.ko"
llvm-readelf -h "$ko" | grep -E 'Machine:.*AArch64'
llvm-readelf -p .modinfo "$ko" | grep -E 'depends=.*aoc_alsa_dev_util'
llvm-nm "$ko" | grep -E ' t aoc_akita_ep1_init$'
echo "Patched Akita machine module compiled and linked. Nothing installed or loaded."
