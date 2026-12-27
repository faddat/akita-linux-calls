#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
# Run in an isolated ARM64 Linux build directory. This never talks to the target.
set -euo pipefail
dir=$(realpath "${1:-.}")
src=$dir/linux
out=$dir/kernel-out
mkdir -p "$out"
install -m 600 "$(dirname "$(realpath "$0")")/ram.config" "$dir/ram.config.current"
cd "$src"
export ARCH=arm64 LLVM=1 KBUILD_BUILD_USER=akita KBUILD_BUILD_HOST=offline
export KBUILD_BUILD_TIMESTAMP="2026-12-27 00:00:00 +0000"
export KCONFIG_NOTIMESTAMP=1
make O="$out" defconfig
scripts/kconfig/merge_config.sh -m -O "$out" "$out/.config" "$dir/omamobile.config" "$dir/kernel.config" "$dir/ram.config.current"
make O="$out" olddefconfig
for item in CONFIG_ARCH_EXYNOS=y CONFIG_ARM64=y CONFIG_BLK_DEV_INITRD=y CONFIG_USB_CONFIGFS_NCM=y CONFIG_USB_CONFIGFS_F_UAC2=y CONFIG_RD_LZ4=y CONFIG_DRM_SIMPLEDRM=y CONFIG_VIRTIO_BLK=y CONFIG_VIRTIO_NET=y CONFIG_SQUASHFS=y CONFIG_SQUASHFS_XATTR=y CONFIG_SQUASHFS_ZSTD=y CONFIG_BLK_DEV_LOOP=y CONFIG_OVERLAY_FS=y CONFIG_SND_ALOOP=m CONFIG_BRCMFMAC=m CONFIG_PHY_ZUMA_PCIE=m CONFIG_PCIE_GS201=m CONFIG_SND_USB_AUDIO=m; do
  grep -Fxq "$item" "$out/.config" || { echo "Missing $item" >&2; exit 1; }
done
if grep -E '^CONFIG_(SCSI_UFSHCD|SCSI_UFS_EXYNOS|EXYNOS_MODEM_IF|PCIE_GS201_CP|TRUSTY|GOOGLE_GSA|CHARGER_MAX77759|CHARGER_MAX77779)=[ym]' "$out/.config"; then
  echo 'Unexpected storage, charger, Trusty or modem configuration' >&2
  exit 1
fi
make O="$out" -j"${JOBS:-6}" Image.gz exynos/google/zuma-akita.dtb modules
make O="$out" INSTALL_MOD_PATH="$dir/modules" INSTALL_MOD_STRIP=1 modules_install
