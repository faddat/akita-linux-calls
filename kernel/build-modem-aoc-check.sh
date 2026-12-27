#!/usr/bin/env bash
# Compile the pinned AoC series and the existing modem modules in isolation,
# plus a disabled Akita audio/modem candidate DT. No install or device access.
set -euo pipefail

script_dir=$(cd -- "$(dirname -- "$0")" && pwd)
kernel_src=${KERNEL_SRC:?set KERNEL_SRC to the private patched kernel tree}
out=${OUT:?set OUT to a separate output directory}
omamobile_config=${OMAMOBILE_CONFIG:?set OMAMOBILE_CONFIG}
device_config=${DEVICE_CONFIG:?set DEVICE_CONFIG}
ram_config=${RAM_CONFIG:?set RAM_CONFIG}
sound_overlay=${SOUND_OVERLAY:?set SOUND_OVERLAY to out/akita-sound.dtsi}
modem_overlay=${MODEM_OVERLAY:?set MODEM_OVERLAY to out/akita-modem.dtsi}
jobs=${JOBS:-3}

if [[ ! -f $kernel_src/Makefile || ! -r $sound_overlay || ! -r $modem_overlay ]]; then
  echo "ERROR: missing kernel source Makefile or candidate overlay" >&2
  exit 2
fi
for marker in \
  'pcie@12100000' \
  'phy@12140000' \
  'compatible = "samsung,s5300-modem"' \
  'compatible = "samsung,exynos-cp"' \
  'compatible = "samsung,exynos-cp-shmem"' \
  'status = "disabled"'; do
  grep -Fq "$marker" "$modem_overlay" || {
    echo "ERROR: modem overlay lacks expected disabled candidate marker: $marker" >&2
    exit 2
  }
done
if (( $(grep -Fc 'status = "disabled"' "$modem_overlay") < 6 )); then
  echo "ERROR: modem overlay does not contain all expected disabled nodes" >&2
  exit 2
fi
if (( $(grep -Fc 'status = "disabled"' "$sound_overlay") < 6 )); then
  echo "ERROR: sound overlay does not contain all expected disabled nodes" >&2
  exit 2
fi
if (( jobs < 1 || jobs > 3 )); then
  echo "ERROR: JOBS must be between 1 and 3" >&2
  exit 2
fi

mkdir -p "$out"
make -C "$kernel_src" O="$out" ARCH=arm64 LLVM=1 defconfig
"$kernel_src/scripts/kconfig/merge_config.sh" -m -O "$out" \
  "$out/.config" "$omamobile_config" "$device_config" "$ram_config" \
  "$script_dir/audio-compile-only.config" \
  "$script_dir/modem-compile-only.config"
make -C "$kernel_src" O="$out" ARCH=arm64 LLVM=1 olddefconfig

for item in \
  CONFIG_PCIE_GS201_CP=m \
  CONFIG_EXYNOS_MODEM_IF=m \
  CONFIG_SHM_IPC=m \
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

# Compile the two offline candidates together without editing the board DTS.
wrapper="$out/akita-audio-modem-check.dts"
preprocessed="$out/akita-audio-modem-check.pp.dts"
candidate_dtb="$out/akita-audio-modem-check.dtb"
printf '#include "%s/arch/arm64/boot/dts/exynos/google/zuma-akita.dts"\n#include "%s"\n#include "%s"\n' \
  "$kernel_src" "$sound_overlay" "$modem_overlay" > "$wrapper"
clang -E -nostdinc -I"$kernel_src/include" \
  -I"$kernel_src/arch/arm64/boot/dts/exynos/google" \
  -x assembler-with-cpp -D__DTS__ "$wrapper" -o "$preprocessed"
"$out/scripts/dtc/dtc" -I dts -O dtb -o "$candidate_dtb" "$preprocessed"

echo "Compile checks passed. AoC and modem modules are compile-only; candidate hardware nodes stay disabled."
