#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
# Use a clean, quiescent ARM64 lab stage. Only the selector runs as root.
set -euo pipefail
export LC_ALL=C
umask 077

refuse() { printf 'App pack build refused. %s\n' "$1" >&2; exit 1; }
[[ $# == 2 || ( $# == 3 && $3 == --samples ) ]] ||
    refuse 'Usage: build.sh APPS_STAGE_ROOT NEW_OUT [--samples]'
[[ $EUID != 0 && $(uname -s) == Linux && $(uname -m) == aarch64 ]] ||
    refuse 'Use an unprivileged ARM64 Linux builder with sudo.'
here=$(dirname -- "$(realpath -e -- "$0")")
root=$1
out=$2
[[ $root == /*/root && $root != *$'\n'* && $out == /* && $out != / &&
   $out != "$root" && $out != "$root"/* && $out != *$'\n'* &&
   ! -e $out && ! -L $out && $(realpath -m -- "$out") == "$out" ]] ||
    refuse 'Use an absolute apps stage and a separate new output directory.'
mkdir -m 700 -- "$out"
image=$out/apps.sqfs
sudo python3 -IB "$here/pack.py" "$root" "${@:3}" |
    mksquashfs - "$image" -tar -noappend -no-progress -no-xattrs -no-exports -all-root \
        -root-mode 0755 -default-mode 0755 -comp xz -b 1M -mem 128M -processors 3 \
        -mkfs-time 0 -all-time 0 -quiet
chmod 600 -- "$image"
digest=$(sha256sum < "$image")
digest=${digest%% *}
python3 -IB "$here/verify_pack.py" "$image" "$digest"
printf '%s  apps.sqfs\n' "$digest" >"$out/apps.sha256"
printf 'Verified the private app pack. Keep its digest with the matching boot build.\n'
