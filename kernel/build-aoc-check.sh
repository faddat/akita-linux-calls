#!/usr/bin/env bash
# Rebuild the PR #313 AoC stack and compile the disabled Akita overlay in an
# isolated tree. This script never installs anything or accesses a device.
set -euo pipefail

script_dir=$(cd -- "$(dirname -- "$0")" && pwd)
kernel_src=${KERNEL_SRC:?set KERNEL_SRC to the private patched kernel tree}
out=${OUT:?set OUT to a separate output directory}
omamobile_config=${OMAMOBILE_CONFIG:?set OMAMOBILE_CONFIG}
device_config=${DEVICE_CONFIG:?set DEVICE_CONFIG}
ram_config=${RAM_CONFIG:?set RAM_CONFIG}
sound_overlay=${SOUND_OVERLAY:?set SOUND_OVERLAY to out/akita-sound.dtsi}
jobs=${JOBS:-4}

if [[ ! -f $kernel_src/Makefile || ! -r $sound_overlay ]]; then
  echo "ERROR: missing kernel source Makefile or sound overlay" >&2
  exit 2
fi
if (( jobs < 1 || jobs > 4 )); then
  echo "ERROR: JOBS must be between 1 and 4" >&2
  exit 2
fi

mkdir -p "$out"
make -C "$kernel_src" O="$out" ARCH=arm64 LLVM=1 defconfig
"$kernel_src/scripts/kconfig/merge_config.sh" -m -O "$out" \
  "$out/.config" "$omamobile_config" "$device_config" "$ram_config" \
  "$script_dir/audio-compile-only.config"
make -C "$kernel_src" O="$out" ARCH=arm64 LLVM=1 olddefconfig

for item in \
  CONFIG_ARCH_EXYNOS=y \
  CONFIG_USB_CONFIGFS_NCM=y \
  CONFIG_USB_CONFIGFS_ACM=y \
  CONFIG_BRCMFMAC=m \
  CONFIG_BRCMFMAC_PCIE=y \
  CONFIG_PCIE_GS201=m \
  CONFIG_PHY_ZUMA_PCIE=m \
  CONFIG_TRUSTY=m \
  CONFIG_GOOGLE_GSA=m \
  CONFIG_GS201_AOC=m \
  CONFIG_GS201_AOC_ALSA=m; do
  grep -Fqx "$item" "$out/.config" || {
    echo "ERROR: olddefconfig dropped $item" >&2
    exit 1
  }
done

make -C "$kernel_src" O="$out" ARCH=arm64 LLVM=1 -j"$jobs" \
  Image.gz exynos/google/zuma-akita.dtb modules

# Test the generated candidate without changing the board DTS. Its audio
# nodes stay disabled; the board's existing USB and Wi-Fi nodes stay intact.
wrapper="$out/akita-sound-check.dts"
preprocessed="$out/akita-sound-check.pp.dts"
sound_dtb="$out/akita-sound-check.dtb"
printf '#include "%s/arch/arm64/boot/dts/exynos/google/zuma-akita.dts"\n#include "%s"\n' \
  "$kernel_src" "$sound_overlay" > "$wrapper"
clang -E -nostdinc -I"$kernel_src/include" \
  -I"$kernel_src/arch/arm64/boot/dts/exynos/google" \
  -x assembler-with-cpp -D__DTS__ "$wrapper" -o "$preprocessed"
"$out/scripts/dtc/dtc" -I dts -O dtb -o "$sound_dtb" "$preprocessed"

echo "Compile checks passed. Candidate Akita audio nodes were compiled from the disabled overlay only."
