#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
# Assemble a private self-contained RAM image in a disposable ARM64 Linux lab.
set -euo pipefail
export LC_ALL=C
umask 077
fail() { printf 'Compact build refused. %s\n' "$1" >&2; exit 1; }
[[ $# == 4 || $# == 5 ]] ||
    fail 'Usage: assemble.sh virt|akita APPS_STAGE_ROOT KERNEL_BUILD NEW_OUT [--usb-network]'
[[ $1 == akita || $1 == virt ]] || fail 'Choose virt or akita.'
[[ $# == 4 || ( $1 == akita && $5 == --usb-network ) ]] ||
    fail 'Only the Akita hardware profile can include --usb-network.'
[[ $EUID != 0 && $(uname -s) == Linux && $(uname -m) == aarch64 ]] ||
    fail 'Use an unprivileged ARM64 Linux builder with sudo.'
src=$(dirname -- "$(realpath -e -- "$0")")
profile=$1
base=$2
kernel=$3/kernel-out
out=$4
for path in "$base" "$3" "$out"; do
    [[ $path == /* && $path != / && /$path/ != */../* && $path != *$'\n'* ]] ||
        fail 'Supply absolute paths without traversal.'
done
[[ ! -e $out && ! -L $out && $(realpath -m -- "$out") == "$out" && $out != "$3"/* && $out != "$base"/* ]] ||
    fail 'Use a new, separate output directory with no symlinks.'
# Make target and prerequisite names cannot contain arbitrary whitespace or
# metacharacters. Only pass a simple absolute path in our BUILD override.
[[ $out =~ ^/[a-zA-Z0-9_./-]+$ ]] || fail 'Use a simple build path.'
[[ -n ${AKITA_CHAT_BINARY:-} && -n ${AKITA_CHAT_SHA256:-} && ! ${AKITA_SAMPLE_DIR+x} ]] ||
    fail 'Set AKITA_CHAT_BINARY and AKITA_CHAT_SHA256 and omit AKITA_SAMPLE_DIR.'
python3 -IB "$src/../apps/payload.py" --check
config=$kernel/.config
dtb=$kernel/arch/arm64/boot/dts/exynos/google/zuma-akita.dtb
image=$kernel/arch/arm64/boot/Image
release=$kernel/include/config/kernel.release
[[ -s $image && ! -L $image && -s $dtb && ! -L $dtb && -f $config &&
   $(fdtget -t s "$dtb" / compatible) == 'google,zuma-akita google,zuma' ]] ||
    fail 'Expected the Akita display kernel build.'
printf '%s\n' '7.3.0-rc6-akita-lab2-03014b76-display330-tmu' | cmp -s - "$release" ||
    fail 'Unexpected kernel release.'
for item in SCSI_UFSHCD PCIE_GS201_CP; do
    grep -Fxq "# CONFIG_$item is not set" "$config" || fail 'Storage and modem must remain disabled.'
done
if grep -Eq '^CONFIG_(EXYNOS_MODEM_IF|TRUSTY|GOOGLE_GSA|CHARGER_MAX77759|CHARGER_MAX77779)=[ym]$' "$config"; then
    fail 'Unexpected modem, audio or power configuration.'
fi
required=(RD_LZ4 BLK_DEV_LOOP SQUASHFS SQUASHFS_XZ OVERLAY_FS)
if [[ $# == 5 ]]; then required+=(USB_CONFIGFS USB_CONFIGFS_NCM); fi
for item in "${required[@]}"; do
    grep -Fxq "CONFIG_$item=y" "$config" || fail "Missing built-in $item."
done

mkdir -m 700 -- "$out"
client=client
if [[ $profile == virt ]]; then client=virtual-client; fi
make -C "$src/../enroll" BUILD="$out/build" \
    CFLAGS='-Os -fstack-protector-strong -D_FORTIFY_SOURCE=2' check check-supervisor supervisor "$client"
sudo mkdir -m 700 -- "$out/stage"
sudo env -u AKITA_SAMPLE_DIR AKITA_CHAT_BINARY="$AKITA_CHAT_BINARY" AKITA_CHAT_SHA256="$AKITA_CHAT_SHA256" \
    python3 -IB "$src/stage.py" "$profile" "$base" "$out/build" "$out/stage/root" "${@:5}"
# Keep the complete tree inaccessible to the non-root account. Stream only
# its final, credential-free SquashFS back to the builder's private folder.
sudo mksquashfs "$out/stage/root" "$out/stage/root.sqfs" -no-xattrs -no-exports \
    -noappend -no-progress -comp xz -b 1M -processors 3 -mkfs-time 0 -all-time 0
sudo cat -- "$out/stage/root.sqfs" >"$out/root.sqfs"
sudo unlink -- "$out/stage/root.sqfs"
"$src/build-initramfs.sh" "$out/root.sqfs" "$release" "$out/boot"
install -m 600 -- "$image" "$out/boot/Image"
install -m 600 -- "$dtb" "$out/boot/zuma-akita.dtb"
(
    cd "$out"
    sha256sum boot/{initramfs.cpio.lz4,Image,zuma-akita.dtb} >SHA256SUMS
    sha256sum -c SHA256SUMS
)
printf 'Built private %s RAM preview inputs. No AOSP images or signatures created.\n' "$profile"
