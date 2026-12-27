#!/usr/bin/env bash
# Compile-only check for the pinned Akita baseline and linux-omamobile PR #330.
set -euo pipefail

usage() {
    echo "usage: $0 BASELINE_TAR_GZ BASELINE_CONFIG [SCRATCH_PARENT]" >&2
    exit 2
}

[[ $# -ge 2 && $# -le 3 ]] || usage
archive=$(realpath "$1")
config=$(realpath "$2")
scratch_parent=${3:-/tmp}
mkdir -p "$scratch_parent"
scratch_parent=$(realpath "$scratch_parent")

baseline_sha=30996f53a04af0dca9f90a74c7bc95ba992caec6d3dd7d1363a201c31db6d703
patch_sha=b2d9d042d09f2be065a76a8b48395371b26444041b6b73522a9533fd87bee0ce
patch_url=https://github.com/derekross/linux-omamobile/pull/330.patch
expected_dir=linux-omamobile-03014b76eb5179e5058bca601d03c3125556d1b6

[[ $(sha256sum "$archive" | awk '{print $1}') == "$baseline_sha" ]] || {
    echo "baseline archive SHA-256 did not match the pinned 03014b76 source" >&2
    exit 1
}
clang --version | grep -q '19\.1\.7' || {
    echo "this check is pinned to Debian LLVM 19.1.7" >&2
    exit 1
}
ld.lld --version | grep -q '19\.1\.7' || {
    echo "this check is pinned to LLD 19.1.7" >&2
    exit 1
}

unpacked_bytes=$(gzip -l "$archive" | awk 'NR == 2 {print $2}')
[[ "$unpacked_bytes" =~ ^[0-9]+$ ]] || { echo "could not size baseline archive" >&2; exit 1; }
max_bytes=$((3 * 1024 * 1024 * 1024))
available_kb=$(df -Pk "$scratch_parent" | awk 'END {print $4}')
needed_kb=$((unpacked_bytes / 1024 + 256 * 1024))
if (( unpacked_bytes > max_bytes || available_kb < needed_kb )); then
    echo "insufficient scratch space for bounded source extraction and object build" >&2
    exit 1
fi

scratch=$(mktemp -d "$scratch_parent/akita-display-check.XXXXXX")
cleanup() { rm -rf -- "$scratch"; }
trap cleanup EXIT HUP INT TERM

tar -xzf "$archive" -C "$scratch"
src="$scratch/$expected_dir"
[[ -f "$src/Makefile" ]] || { echo "expected baseline source tree was not in archive" >&2; exit 1; }
[[ $(awk '/^VERSION =/ {v=$3} /^PATCHLEVEL =/ {p=$3} /^SUBLEVEL =/ {s=$3} /^EXTRAVERSION =/ {e=$3} END {print v "." p "." s e}' "$src/Makefile") == 7.3.0-rc6 ]] || {
    echo "baseline kernel version was not 7.3.0-rc6" >&2
    exit 1
}

curl -fsSL "$patch_url" -o "$scratch/pr-330.patch"
[[ $(sha256sum "$scratch/pr-330.patch" | awk '{print $1}') == "$patch_sha" ]] || {
    echo "PR #330 patch bytes changed; refusing to compile an unpinned series" >&2
    exit 1
}
git -C "$src" apply --check "$scratch/pr-330.patch"
git -C "$src" apply "$scratch/pr-330.patch"

out="$scratch/out"
mkdir -p "$out"
cp "$config" "$out/.config"
scripts_config="$src/scripts/config"
"$scripts_config" --file "$out/.config" -m DRM_PANEL_GOOGLE_AK3B

make -C "$src" O="$out" ARCH=arm64 CROSS_COMPILE=aarch64-linux-gnu- LLVM=1 olddefconfig
for symbol in DRM_GS_DSIM_CMD DRM_GS_DECON DRM_PANEL_GOOGLE_AK3B; do
    grep -qx "CONFIG_${symbol}=m" "$out/.config" || {
        echo "required module option missing after olddefconfig: CONFIG_${symbol}" >&2
        exit 1
    }
done

make -C "$src" -j2 O="$out" ARCH=arm64 CROSS_COMPILE=aarch64-linux-gnu- LLVM=1 \
    exynos/google/zuma-akita.dtb \
    drivers/gpu/drm/panel/panel-google-ak3b.o \
    drivers/gpu/drm/google/gs-dsim-cmd.o \
    drivers/gpu/drm/google/gs-decon.o

dtb="$out/arch/arm64/boot/dts/exynos/google/zuma-akita.dtb"
dtc -I dtb -O dts "$dtb" > "$scratch/zuma-akita.dts"
grep -q 'compatible = "google,ak3b";' "$scratch/zuma-akita.dts"
grep -q 'size = <0x4000000>;' "$scratch/zuma-akita.dts"
for artifact in \
    "$dtb" \
    "$out/drivers/gpu/drm/panel/panel-google-ak3b.o" \
    "$out/drivers/gpu/drm/google/gs-dsim-cmd.o" \
    "$out/drivers/gpu/drm/google/gs-decon.o"; do
    [[ -s "$artifact" ]] || { echo "missing compile artifact: $artifact" >&2; exit 1; }
done

scratch_bytes=$(du -sb "$scratch" "$archive" | awk '{sum += $1} END {print sum}')
(( scratch_bytes <= max_bytes )) || { echo "scratch usage exceeded 3 GiB" >&2; exit 1; }
echo "PASS: pinned PR #330 applied to the pinned Akita 7.3.0-rc6 source"
echo "PASS: AK3B/DECON/DSIM config, Akita DTB, and three changed driver objects built"
echo "PASS: AK3B binding and 64 MiB display pool are present in the compiled DTB"
echo "Working set, including input archive: $((scratch_bytes / 1024 / 1024)) MiB"
