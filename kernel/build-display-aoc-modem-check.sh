#!/usr/bin/env bash
# Build pinned #330 display support with the existing #313 and modem modules.
# This only compiles; it does not install, flash, or access a device.
set -euo pipefail

script_dir=$(cd -- "$(dirname -- "$0")" && pwd)
kernel_src=${KERNEL_SRC:?set KERNEL_SRC to the private kernel source tree}
out=${OUT:?set OUT to a separate kernel output directory}
baseline_archive=${BASELINE_ARCHIVE:?set BASELINE_ARCHIVE to the pinned 03014b76 source archive}
pr313_patch=${PR313_PATCH:?set PR313_PATCH to the pinned #313 patch}
pr330_patch=${PR330_PATCH:?set PR330_PATCH to the pinned #330 patch}
omamobile_config=${OMAMOBILE_CONFIG:?set OMAMOBILE_CONFIG}
device_config=${DEVICE_CONFIG:?set DEVICE_CONFIG}
ram_config=${RAM_CONFIG:?set RAM_CONFIG}
sound_overlay=${SOUND_OVERLAY:?set SOUND_OVERLAY to out/akita-sound.dtsi}
modem_overlay=${MODEM_OVERLAY:?set MODEM_OVERLAY to out/akita-modem.dtsi}
jobs=${JOBS:-3}

baseline_sha=30996f53a04af0dca9f90a74c7bc95ba992caec6d3dd7d1363a201c31db6d703
pr313_sha=bff4cc9ae6a313c4c90a6edfbd92431b6c48d8abd2291441314c32f5a243abff
patch_sha=b2d9d042d09f2be065a76a8b48395371b26444041b6b73522a9533fd87bee0ce

if [[ ! -f $kernel_src/Makefile || ! -r $baseline_archive || ! -r $pr313_patch || \
      ! -r $pr330_patch || ! -r $sound_overlay || ! -r $modem_overlay ]]; then
  echo "ERROR: missing kernel source, pinned archive/patch, or candidate overlay" >&2
  exit 2
fi
if (( jobs < 1 || jobs > 3 )); then
  echo "ERROR: JOBS must be between 1 and 3" >&2
  exit 2
fi
clang --version | grep -q '19\.1\.7' || {
  echo "ERROR: this check is pinned to Debian LLVM 19.1.7" >&2
  exit 1
}
ld.lld --version | grep -q '19\.1\.7' || {
  echo "ERROR: this check is pinned to LLD 19.1.7" >&2
  exit 1
}
[[ $(sha256sum "$baseline_archive" | awk '{print $1}') == "$baseline_sha" ]] || {
  echo "ERROR: baseline archive SHA-256 does not match pinned 03014b76 source" >&2
  exit 1
}
[[ $(sha256sum "$pr313_patch" | awk '{print $1}') == "$pr313_sha" ]] || {
  echo "ERROR: PR #313 patch SHA-256 does not match the pinned AoC series" >&2
  exit 1
}
[[ $(sha256sum "$pr330_patch" | awk '{print $1}') == "$patch_sha" ]] || {
  echo "ERROR: PR #330 patch SHA-256 does not match the pinned series" >&2
  exit 1
}
kernel_version=$(awk '/^VERSION =/ {v=$3} /^PATCHLEVEL =/ {p=$3} /^SUBLEVEL =/ {s=$3} /^EXTRAVERSION =/ {e=$3} END {print v "." p "." s e}' "$kernel_src/Makefile")
[[ $kernel_version == 7.3.0-rc6 ]] || {
  echo "ERROR: expected Linux 7.3.0-rc6 source" >&2
  exit 1
}
if ! grep -Fq 'config GS201_AOC_ALSA' "$kernel_src/drivers/soc/google/Kconfig"; then
  git -C "$kernel_src" apply --check "$pr313_patch"
  git -C "$kernel_src" apply "$pr313_patch"
else
  git -C "$kernel_src" apply --reverse --check "$pr313_patch"
fi
grep -Fq 'config GS201_AOC_ALSA' "$kernel_src/drivers/soc/google/Kconfig" || {
  echo "ERROR: PR #313 AoC source is not present after its pinned patch" >&2
  exit 1
}

# Apply PR #330 once; if it is present already, verify its characteristic
# panel and board changes before continuing.
panel_kconfig="$kernel_src/drivers/gpu/drm/panel/Kconfig"
panel_driver="$kernel_src/drivers/gpu/drm/panel/panel-google-ak3b.c"
akita_dts="$kernel_src/arch/arm64/boot/dts/exynos/google/zuma-akita.dts"
if [[ -f $panel_driver ]] && grep -Fq 'config DRM_PANEL_GOOGLE_AK3B' "$panel_kconfig" && \
   grep -Fq 'compatible = "google,ak3b"' "$akita_dts"; then
  git -C "$kernel_src" apply --reverse --check "$pr330_patch"
  echo "Pinned PR #330 changes already present."
else
  git -C "$kernel_src" apply --check "$pr330_patch"
  git -C "$kernel_src" apply "$pr330_patch"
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

mkdir -p "$out"
make -C "$kernel_src" O="$out" ARCH=arm64 LLVM=1 defconfig
"$kernel_src/scripts/kconfig/merge_config.sh" -m -O "$out" \
  "$out/.config" "$omamobile_config" "$device_config" "$ram_config" \
  "$script_dir/audio-compile-only.config" \
  "$script_dir/modem-compile-only.config" \
  "$script_dir/display-compile-only.config"
make -C "$kernel_src" O="$out" ARCH=arm64 LLVM=1 olddefconfig

for item in \
  CONFIG_DRM_GS_DECON=m \
  CONFIG_DRM_GS_DSIM_CMD=m \
  CONFIG_DRM_PANEL_GOOGLE_AK3B=m \
  CONFIG_PCIE_GS201_CP=m \
  CONFIG_EXYNOS_MODEM_IF=m \
  CONFIG_SHM_IPC=m \
  CONFIG_GS201_AOC_ALSA=m \
  CONFIG_TRUSTY=m \
  CONFIG_GOOGLE_GSA=m; do
  grep -Fqx "$item" "$out/.config" || {
    echo "ERROR: olddefconfig dropped $item" >&2
    exit 1
  }
done

make -C "$kernel_src" O="$out" ARCH=arm64 LLVM=1 -j"$jobs" \
  Image.gz exynos/google/zuma-akita.dtb modules

# Build a separate diagnostic DTB from the Akita display DTS plus disabled
# audio/modem candidates. No board DTS is edited by the candidates.
wrapper="$out/akita-display-audio-modem-check.dts"
preprocessed="$out/akita-display-audio-modem-check.pp.dts"
candidate_dtb="$out/akita-display-audio-modem-check.dtb"
printf '#include "%s"\n#include "%s"\n#include "%s"\n' \
  "$akita_dts" "$sound_overlay" "$modem_overlay" > "$wrapper"
clang -E -nostdinc -I"$kernel_src/include" \
  -I"$kernel_src/arch/arm64/boot/dts/exynos/google" \
  -x assembler-with-cpp -D__DTS__ "$wrapper" -o "$preprocessed"
"$out/scripts/dtc/dtc" -I dts -O dtb -o "$candidate_dtb" "$preprocessed"

base_dtb="$out/arch/arm64/boot/dts/exynos/google/zuma-akita.dtb"
base_text="$out/zuma-akita-display-check.dts"
dtc -I dtb -O dts "$base_dtb" > "$base_text"
grep -Fq 'compatible = "google,ak3b";' "$base_text"
grep -Fq 'size = <0x4000000>;' "$base_text"

for artifact in \
  "$out/arch/arm64/boot/Image.gz" \
  "$base_dtb" \
  "$candidate_dtb" \
  "$out/drivers/gpu/drm/panel/panel-google-ak3b.ko" \
  "$out/drivers/gpu/drm/google/gs-dsim-cmd.ko" \
  "$out/drivers/gpu/drm/google/gs-decon.ko" \
  "$out/drivers/pci/controller/dwc/pcie-gs201-cp.ko" \
  "$out/drivers/soc/google/cpif/cpif.ko" \
  "$out/drivers/soc/google/cpif/shm_ipc.ko" \
  "$out/drivers/soc/google/aoc/alsa/aoc_alsa_dev.ko"; do
  [[ -s $artifact ]] || { echo "ERROR: missing compile artifact: $artifact" >&2; exit 1; }
done

echo "PASS: pinned PR #330 applied to the #313-patched 7.3.0-rc6 source"
echo "PASS: Image.gz, full module linkage, Akita display DTB, and candidate DTB built"
echo "PASS: AK3B/DECON/DSIM, AoC capture, and S5300 modules compiled; audio/modem candidates remain disabled"
echo "Compile-only. No firmware, phone I/O, or board activation was performed."
