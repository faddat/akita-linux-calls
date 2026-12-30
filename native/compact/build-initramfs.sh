#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
# Package one trusted, credential-free compact SquashFS without mounting it.
set -euo pipefail
export LC_ALL=C
umask 077
fail() { printf 'Compact initramfs refused. %s\n' "$1" >&2; exit 1; }
[[ $# == 3 ]] || fail 'Expected absolute root.sqfs, kernel.release and a fresh output directory.'
[[ $EUID != 0 && $(uname -s) == Linux && $(uname -m) == aarch64 ]] || fail 'Use an unprivileged ARM64 Linux builder.'
root=$1
release=$2
out=$3
src=$(dirname -- "$(realpath -e -- "$0")")
pin=7.3.0-rc6-akita-lab2-03014b76-display330-tmu
for input in "$root" "$release"; do
    [[ $input == /* && -f $input && ! -L $input ]] || fail 'Expected absolute regular inputs.'
done
[[ $out == /* && ! -e $out && ! -L $out ]] || fail 'Expected a fresh absolute output directory.'
printf '%s\n' "$pin" | cmp -s - "$release" || fail 'Unexpected kernel release.'
size=$(stat -c %s -- "$root")
(( size > 4096 && size <= 120 * 1024 * 1024 )) || fail 'Unexpected embedded root size.'
[[ $(head -c 4 -- "$root") == hsqs ]] || fail 'Expected SquashFS.'
busybox=/bin/busybox
elf=$(file -Lb -- "$busybox")
[[ $elf == *'ELF 64-bit LSB'* && $elf == *'ARM aarch64'* &&
   ( $elf == *'statically linked'* || $elf == *'static-pie linked'* ) ]] || fail 'Install ARM64 busybox-static.'
applets=$("$busybox" --list)

mkdir -m 700 -- "$out"
stage=$(mktemp -d -- "$out/.stage.XXXXXXXX")
trap 'rm -rf -- "$stage"' EXIT
tree=$stage/tree
mkdir -m 0755 "$tree"
mkdir -m 0755 "$tree"/{bin,dev,etc,newroot,proc,run,sys}
install -m 0755 -- "$busybox" "$tree/bin/busybox"
install -m 0755 -- "$src/init" "$tree/init"
# Restrict the applet names to what PID 1 needs. It has no login or rescue path.
for applet in sh blockdev cat chmod cmp grep ip mkdir mount mv readlink sha256sum sleep stat switch_root uname; do
    grep -Fxq "$applet" <<<"$applets" || fail "Missing BusyBox applet $applet."
    if [[ $applet != sh ]]; then ln -s busybox "$tree/bin/$applet"; fi
done
printf '%s\n' "$pin" >"$tree/etc/kernel.release"
install -m 0600 -- "$root" "$tree/root.sqfs"
cmp -s -- "$root" "$tree/root.sqfs" || fail 'Root changed during staging.'
unsquashfs -s "$tree/root.sqfs" >/dev/null || fail 'Invalid SquashFS superblock.'
# Check the compact selector's account and first-boot invariants without extracting files.
unsquashfs -cat "$tree/root.sqfs" etc/shadow | awk -F: '
    NF != 9 || $2 != "!" { bad=1 }
    $1 == "root" { root++ }
    $1 == "handset" { handset++ }
    END { exit bad || root != 1 || handset != 1 }
' || fail 'Expected locked compact accounts without password material.'
unsquashfs -cat "$tree/root.sqfs" etc/machine-id | cmp -s - /dev/null ||
    fail 'Expected an empty machine ID.'
sum=$(sha256sum <"$tree/root.sqfs")
printf '%s %s\n' "$size" "${sum%% *}" >"$tree/etc/root.spec"
image=$stage/initramfs.cpio.lz4
(
    cd -- "$tree"
    find . -exec touch -h -d @0 {} +
    find . -print0 | sort -z | cpio -o --quiet --null --reproducible --owner=0:0 -H newc |
        lz4 -q -l -12 -c >"$image"
)
bytes=$(stat -c %s -- "$image")
(( bytes > 0 && bytes <= 66900000 )) || fail "$bytes bytes exceeds the 66900000-byte budget."
chmod 0600 "$image"
mv -- "$image" "$out/initramfs.cpio.lz4"
printf 'Compact initramfs built in %s bytes.\n' "$bytes"
