#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
# Assemble a private self-contained RAM image in a disposable ARM64 Linux lab.
set -euo pipefail
export LC_ALL=C
umask 077
fail() { printf 'Compact build refused. %s\n' "$1" >&2; exit 1; }
pack=()
if [[ $# -ge 7 && ${*: -3:1} == --app-pack ]]; then
    [[ ${*: -2:1} == /* && ${*: -1} =~ ^[a-f0-9]{64}$ ]] ||
        fail 'Finish with --app-pack, the absolute app layer path and its trusted SHA-256.'
    pack=("${@: -3}")
    set -- "${@:1:$#-3}"
fi
apps=()
if [[ $# -ge 5 && ${!#} == --built-in-apps ]]; then
    apps=(--built-in-apps)
    set -- "${@:1:$#-1}"
fi
[[ $# == 4 || $# == 5 || $# == 7 || $# == 8 ]] ||
    fail 'Usage: assemble.sh virt|akita APPS_STAGE_ROOT KERNEL_BUILD NEW_OUT [--silent-calls | [--usb-network] [--wifi-lan WIFI REGDB]] [--built-in-apps] [--app-pack ABS SHA256]'
[[ $1 == akita || $1 == virt ]] || fail 'Choose virt or akita.'
[[ $# == 4 || $1 == akita || ( $# == 5 && $5 == --silent-calls ) ]] || fail 'Hardware options require akita.'
usb=no
wifi=no
if [[ $1 == akita && ( $# == 5 || $# == 8 ) ]]; then
    [[ $5 == --usb-network ]] || fail 'Expected --usb-network before any Wi-Fi arguments.'
    usb=yes
fi
if [[ $# == 7 || $# == 8 ]]; then
    [[ ${*: -3:1} == --wifi-lan && ${*: -2:1} == /* && ${*: -1} == /* ]] ||
        fail 'Use --wifi-lan followed by absolute paths to private firmware and regulatory data.'
    wifi=yes
fi
[[ ${#pack[@]} == 0 || $1 == virt || $usb == yes ]] || fail 'The Akita app pack requires --usb-network.'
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
if [[ $usb == yes ]]; then required+=(USB_CONFIGFS USB_CONFIGFS_NCM); fi
if [[ $wifi == yes ]]; then
    # wlan/control.py checks /proc/config.gz and the Akita NCM capability
    # even when the optional USB service is omitted.
    required+=(IKCONFIG IKCONFIG_PROC)
    if [[ $usb == no ]]; then required+=(USB_CONFIGFS_NCM); fi
    if ! grep -Fxq '# CONFIG_PHY_SAMSUNG_UFS is not set' "$config" ||
            grep -Eq '^CONFIG_(SCSI_UFS|PHY_SAMSUNG_UFS=|PCIE_GS201_CP=|EXYNOS_MODEM_IF=)' "$config"; then
        fail 'Wi-Fi requires disabled UFS, UFS PHY and modem settings.'
    fi
    required+=(CFG80211_REQUIRE_SIGNED_REGDB CFG80211_USE_KERNEL_REGDB_KEYS BRCMFMAC_PCIE)
    for item in RFKILL CFG80211 PHY_ZUMA_PCIE PCIE_GS201 BRCMUTIL BRCMFMAC; do
        grep -Fxq "CONFIG_$item=m" "$config" || fail "Expected $item as a loadable module."
    done
fi
for item in "${required[@]}"; do
    grep -Fxq "CONFIG_$item=y" "$config" || fail "Missing built-in $item."
done
if [[ $wifi == yes ]]; then
    python3 -IB "$src/../../wifi/akita_lab_preflight.py" --wifi-dtb-only --dtb "$dtb" ||
        fail 'Unexpected Akita Wi-Fi device tree.'
    echo 'Private Wi-Fi profile selected. Never publish the generated files.'
fi

mkdir -m 700 -- "$out"
client=client
if [[ $profile == virt ]]; then client=virtual-client; fi
make -C "$src/../enroll" BUILD="$out/build" \
    CFLAGS='-Os -fstack-protector-strong -D_FORTIFY_SOURCE=2' check check-supervisor supervisor "$client"
sudo mkdir -m 700 -- "$out/stage"
sudo env -u AKITA_SAMPLE_DIR AKITA_CHAT_BINARY="$AKITA_CHAT_BINARY" AKITA_CHAT_SHA256="$AKITA_CHAT_SHA256" \
    python3 -IB "$src/stage.py" "$profile" "$base" "$out/build" "$out/stage/root" "${@:5}" "${apps[@]}" "${pack[@]}"
# Keep the complete tree inaccessible to the non-root account. Copy only
# its final SquashFS back to the builder's private folder.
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
