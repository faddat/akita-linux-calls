#!/usr/bin/env bash
# Build a separate, offline Akita display lab kernel from pinned #330 only.
# It preserves native/ram.config safety policy and never installs globally.
set -euo pipefail

repo_kernel_dir=$(cd -- "$(dirname -- "$0")" && pwd)
baseline_archive=${BASELINE_ARCHIVE:?set BASELINE_ARCHIVE to the pinned 03014b76 archive}
pr313_patch=${PR313_PATCH:?set PR313_PATCH to the pinned #313 patch for the no-audio guard}
pr330_patch=${PR330_PATCH:?set PR330_PATCH to the pinned linux-omamobile #330 patch}
omamobile_config=${OMAMOBILE_CONFIG:?set OMAMOBILE_CONFIG}
device_config=${DEVICE_CONFIG:?set DEVICE_CONFIG}
ram_config=${RAM_CONFIG:?set RAM_CONFIG, normally native/ram.config}
variant_root=${VARIANT_ROOT:?set VARIANT_ROOT to a new, empty private directory}
jobs=${JOBS:-3}

baseline_sha=30996f53a04af0dca9f90a74c7bc95ba992caec6d3dd7d1363a201c31db6d703
pr313_sha=bff4cc9ae6a313c4c90a6edfbd92431b6c48d8abd2291441314c32f5a243abff
patch_sha=b2d9d042d09f2be065a76a8b48395371b26444041b6b73522a9533fd87bee0ce
expected_dir=linux-omamobile-03014b76eb5179e5058bca601d03c3125556d1b6
expected_release=7.3.0-rc6-akita-lab2-03014b76-display330

if (( jobs < 1 || jobs > 3 )); then
  echo "ERROR: JOBS must be between 1 and 3" >&2
  exit 2
fi
for input in "$baseline_archive" "$pr313_patch" "$pr330_patch" "$omamobile_config" "$device_config" "$ram_config"; do
  [[ -r $input ]] || { echo "ERROR: unreadable input: $input" >&2; exit 2; }
done
[[ -d $variant_root ]] || { echo "ERROR: VARIANT_ROOT must already exist and be empty" >&2; exit 2; }
if [[ -n $(find "$variant_root" -mindepth 1 -maxdepth 1 -print -quit) ]]; then
  echo "ERROR: VARIANT_ROOT is not empty; refusing to touch existing products" >&2
  exit 2
fi

clang --version | grep -q '19\.1\.7' || {
  echo "ERROR: this variant recipe is pinned to Debian LLVM 19.1.7" >&2
  exit 1
}
ld.lld --version | grep -q '19\.1\.7' || {
  echo "ERROR: this variant recipe is pinned to LLD 19.1.7" >&2
  exit 1
}
[[ $(sha256sum "$baseline_archive" | awk '{print $1}') == "$baseline_sha" ]] || {
  echo "ERROR: baseline archive SHA-256 does not match pinned 03014b76 source" >&2
  exit 1
}
[[ $(sha256sum "$pr313_patch" | awk '{print $1}') == "$pr313_sha" ]] || {
  echo "ERROR: PR #313 guard patch SHA-256 does not match the pinned AoC series" >&2
  exit 1
}
[[ $(sha256sum "$pr330_patch" | awk '{print $1}') == "$patch_sha" ]] || {
  echo "ERROR: PR #330 patch SHA-256 does not match pinned five-commit series" >&2
  exit 1
}

unpacked_bytes=$(gzip -l "$baseline_archive" | awk 'NR == 2 {print $2}')
[[ $unpacked_bytes =~ ^[0-9]+$ ]] || { echo "ERROR: could not size archive" >&2; exit 1; }
max_bytes=$((5 * 1024 * 1024 * 1024))
available_kb=$(df -Pk "$variant_root" | awk 'END {print $4}')
needed_kb=$((unpacked_bytes / 1024 + 3 * 1024 * 1024))
if (( unpacked_bytes > max_bytes || available_kb < needed_kb )); then
  echo "ERROR: insufficient free space for the bounded 5 GiB private variant" >&2
  exit 1
fi

tar -xzf "$baseline_archive" -C "$variant_root"
src="$variant_root/$expected_dir"
out="$variant_root/out"
modules="$variant_root/modules"
ram_copy="$variant_root/ram.config.current"
[[ -f $src/Makefile ]] || { echo "ERROR: pinned source tree missing" >&2; exit 1; }
kernel_version=$(awk '/^VERSION =/ {v=$3} /^PATCHLEVEL =/ {p=$3} /^SUBLEVEL =/ {s=$3} /^EXTRAVERSION =/ {e=$3} END {print v "." p "." s e}' "$src/Makefile")
[[ $kernel_version == 7.3.0-rc6 ]] || { echo "ERROR: wrong kernel version: $kernel_version" >&2; exit 1; }
if git -C "$src" apply --reverse --check "$pr313_patch" >/dev/null 2>&1; then
  echo "ERROR: pinned PR #313 series is already applied to display-only source" >&2
  exit 1
fi
git -C "$src" apply --check "$pr313_patch" >/dev/null 2>&1 || {
  echo "ERROR: source is not the clean pinned baseline for the PR #313 absence check" >&2
  exit 1
}

git -C "$src" apply --check "$pr330_patch"
git -C "$src" apply "$pr330_patch"
# Keep this build source immutable after the pinned display patch is applied.
chmod -R a-w "$src"
install -m 600 "$ram_config" "$ram_copy"
mkdir -p "$out" "$modules"

export ARCH=arm64 LLVM=1 KBUILD_BUILD_USER=akita KBUILD_BUILD_HOST=offline
export KBUILD_BUILD_TIMESTAMP="2026-12-27 00:00:00 +0000"
export KCONFIG_NOTIMESTAMP=1
make -C "$src" O="$out" defconfig
"$src/scripts/kconfig/merge_config.sh" -m -O "$out" \
  "$out/.config" "$omamobile_config" "$device_config" "$ram_copy" \
  "$repo_kernel_dir/display-lab-variant.config"
make -C "$src" O="$out" olddefconfig

for item in \
  CONFIG_ARCH_EXYNOS=y \
  CONFIG_ARM64=y \
  CONFIG_BLK_DEV_INITRD=y \
  CONFIG_USB_CONFIGFS_NCM=y \
  CONFIG_USB_CONFIGFS_F_UAC2=y \
  CONFIG_USB_CONFIGFS_ACM=y \
  CONFIG_USB_GADGET=y \
  CONFIG_USB_CONFIGFS=y \
  CONFIG_USB_DWC3=y \
  CONFIG_USB_DWC3_DUAL_ROLE=y \
  CONFIG_RD_LZ4=y \
  CONFIG_DRM_SIMPLEDRM=y \
  CONFIG_VIRTIO_BLK=y \
  CONFIG_VIRTIO_NET=y \
  CONFIG_SQUASHFS=y \
  CONFIG_SQUASHFS_XATTR=y \
  CONFIG_SQUASHFS_ZSTD=y \
  CONFIG_BLK_DEV_LOOP=y \
  CONFIG_OVERLAY_FS=y \
  CONFIG_SND_ALOOP=m \
  CONFIG_SND_USB_AUDIO=m \
  CONFIG_BRCMFMAC=m \
  CONFIG_PHY_ZUMA_PCIE=m \
  CONFIG_PCIE_GS201=m \
  CONFIG_DRM_SIMPLEDRM=y \
  CONFIG_DRM_GS_DECON=m \
  CONFIG_DRM_GS_DSIM_CMD=m \
  CONFIG_DRM_PANEL_GOOGLE_AK3B=m; do
  grep -Fqx "$item" "$out/.config" || {
    echo "ERROR: olddefconfig dropped required native/display option $item" >&2
    exit 1
  }
done
if grep -E '^CONFIG_(SCSI_UFSHCD|SCSI_UFS_EXYNOS|PHY_SAMSUNG_UFS|BLK_DEV_BSG|CHR_DEV_SG|EXYNOS_MODEM_IF|PCIE_GS201_CP|EXYNOS_GNSS_IF_SPI|TRUSTY|GOOGLE_GSA|GS201_AOC|CHARGER_MAX77759|CHARGER_MAX77779)=[ym]' "$out/.config"; then
  echo "ERROR: unexpected UFS, radio, AoC/Trusty, or charger config" >&2
  exit 1
fi
grep -Fqx 'CONFIG_LOCALVERSION="-akita-lab2-03014b76-display330"' "$out/.config"
grep -Fqx '# CONFIG_LOCALVERSION_AUTO is not set' "$out/.config"

# `kernelrelease` derives the configured suffix from the generated output
# config; prepare creates the release file before we verify the module ABI.
make -C "$src" O="$out" prepare
kernel_release=$(make -s -C "$src" O="$out" kernelrelease)
[[ $kernel_release == "$expected_release" ]] || {
  echo "ERROR: KERNELRELEASE mismatch: expected $expected_release, got $kernel_release" >&2
  exit 1
}
make -C "$src" O="$out" -j"$jobs" Image.gz exynos/google/zuma-akita.dtb modules
make -C "$src" O="$out" INSTALL_MOD_PATH="$modules" INSTALL_MOD_STRIP=1 modules_install

dtb="$out/arch/arm64/boot/dts/exynos/google/zuma-akita.dtb"
dtb_text="$variant_root/zuma-akita.dts"
dtc -I dtb -O dts "$dtb" > "$dtb_text"
grep -Fq 'compatible = "google,ak3b";' "$dtb_text"
grep -Fq 'size = <0x4000000>;' "$dtb_text"
if grep -Eq 'samsung,exynos-cp|samsung,s5300-modem|google,akita-aoc-sound' "$dtb_text"; then
  echo "ERROR: display-only DTB unexpectedly contains modem/AoC candidates" >&2
  exit 1
fi
module_root="$modules/lib/modules/$kernel_release/kernel"
[[ -d $module_root ]] || { echo "ERROR: modules_install used a different KERNELRELEASE" >&2; exit 1; }
panel_vermagic=$(readelf -p .modinfo "$module_root/drivers/gpu/drm/panel/panel-google-ak3b.ko" \
  | sed -n 's/.*vermagic=\([^ ]*\).*/\1/p')
[[ $panel_vermagic == "$kernel_release" ]] || {
  echo "ERROR: panel module vermagic does not match $kernel_release: $panel_vermagic" >&2
  exit 1
}
for module in \
  drivers/gpu/drm/panel/panel-google-ak3b.ko \
  drivers/gpu/drm/google/gs-decon.ko \
  drivers/gpu/drm/google/gs-dsim-cmd.ko \
  drivers/pci/controller/dwc/pcie-gs201.ko \
  drivers/phy/samsung/phy-zuma-pcie.ko \
  drivers/net/wireless/broadcom/brcm80211/brcmfmac/brcmfmac.ko; do
  [[ -s $module_root/$module ]] || { echo "ERROR: shipped module missing: $module" >&2; exit 1; }
done

installed_modules=$(find "$module_root" -type f -name '*.ko*' | wc -l | tr -d ' ')
root_bytes=$(du -sb "$variant_root" | awk '{print $1}')
(( root_bytes <= max_bytes )) || { echo "ERROR: private variant exceeded 5 GiB" >&2; exit 1; }
{
  echo "BASELINE_ARCHIVE_SHA256=$baseline_sha"
  echo "PR313_ABSENCE_GUARD_PATCH_SHA256=$pr313_sha"
  echo "PR330_PATCH_SHA256=$patch_sha"
  echo "RAM_CONFIG_SHA256=$(sha256sum "$ram_copy" | awk '{print $1}')"
  echo "KERNELRELEASE=$kernel_release"
  echo "CONFIG_SHA256=$(sha256sum "$out/.config" | awk '{print $1}')"
  echo "IMAGE_GZ_SHA256=$(sha256sum "$out/arch/arm64/boot/Image.gz" | awk '{print $1}')"
  echo "AKITA_DTB_SHA256=$(sha256sum "$dtb" | awk '{print $1}')"
  echo "INSTALLED_MODULES=$installed_modules"
  echo "VARIANT_BYTES=$root_bytes"
} > "$variant_root/manifest.txt"

echo "PASS: pinned #330 display-only variant built with native Akita flags"
echo "PASS: UFS/radio/AoC/Trusty/charger guards and NCM checked"
echo "PASS: exact KERNELRELEASE $kernel_release used by installed modules"
echo "PASS: display DTB and full shipped modules retained under $variant_root"
echo "Compile-only; no phone, firmware, flashing, boot, or register I/O."
kernel_out="$variant_root/kernel-out"
[[ ! -e $kernel_out && ! -L $kernel_out ]] || {
  echo "ERROR: kernel-out path already exists; refusing to replace it" >&2
  exit 1
}
ln -s out "$kernel_out"
echo "PASS: fresh kernel-out -> out link is available for native/assemble-lab.sh"
echo "KERNEL_OUT_SYMLINK=kernel-out->out" >> "$variant_root/manifest.txt"
