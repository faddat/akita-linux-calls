#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
# Arguments: root.sqfs, kernel.release, fresh private output, client public key.
# Set AKITA_LOADER_TIMEOUT=600 only for the optional Akita bootloader request.
set -euo pipefail
umask 077
src=$(dirname "$(realpath "$0")")
[[ $# = 4 && $(uname -m) == aarch64 ]] || { echo "Usage on ARM64 Linux: $0 root.sqfs kernel.release NEWDIR client.pub" >&2; exit 1; }
root=$(realpath "$1")
[[ -f "$root" && $(head -c 4 "$root") = hsqs ]]
size=$(stat -c %s "$root")
(( size > 4096 && size < 1536 * 1024 * 1024 ))
[[ $(wc -l < "$4") = 1 ]] && grep -q '^ssh-ed25519 ' "$4" || exit 1
ssh-keygen -lf "$4" >/dev/null
[[ $(cat "$2") =~ ^[A-Za-z0-9.+_-]+$ ]]
if [[ ${AKITA_LOADER_TIMEOUT+x} ]]; then
  "$src/check-loader-timeout.sh" "$2"
fi
file -L /bin/busybox | grep -q 'statically linked'
mkdir -m 700 "$3"
out=$(realpath "$3")
tree=$out/tree
mkdir -p "$tree"/{dev,sys,proc,run,newroot,tmp,bin,sbin,root/.ssh,etc,var}
ln -s /run "$tree/var/run"
install -m 755 /bin/busybox "$tree/bin/"
install -m 755 /usr/sbin/dropbear "$tree/sbin/"
ldd /usr/sbin/dropbear | awk '/=> \//{print $3} /^[[:space:]]*\//{print $1}' | sort -u |
  while read -r lib; do install -D -m 755 "$lib" "$tree$lib"; done
test -x "$tree/lib/ld-linux-aarch64.so.1"
install -m 755 "$src/init" "$tree/init"
install -m 755 "$src/receive" "$tree/bin/receive"
if [[ ${AKITA_LOADER_TIMEOUT+x} ]]; then
  helper=$tree/sbin/akita-loader-timeout
  cc -std=c11 -Os -Wall -Wextra -Werror -static -s \
    "-DAKITA_RELEASE=\"$(cat "$2")\"" "$src/akita-loader-timeout.c" -o "$helper"
  file -L "$helper" | grep -q 'statically linked'
  chmod 755 "$helper"
fi
install -m 600 "$4" "$tree/root/.ssh/authorized_keys"
install -m 600 "$2" "$tree/etc/kernel.release"
printf '%s %s\n' "$size" "$(sha256sum "$root" | cut -d' ' -f1)" >"$tree/etc/root.spec"
printf 'root:x:0:0:RAM loader:/root:/bin/sh\n' >"$tree/etc/passwd"
printf 'root:x:0:\n' >"$tree/etc/group"
printf '/bin/sh\n' >"$tree/etc/shells"
ssh-keygen -q -t ed25519 -N '' -C akita-ephemeral-host -f "$tree/etc/host"
mv "$tree/etc/host.pub" "$out/host.pub"
dropbearconvert openssh dropbear "$tree/etc/host" "$tree/etc/host.dropbear"
cd "$tree"
find . -print0 | LC_ALL=C sort -z | cpio --null -o --owner=0:0 -H newc | lz4 -l -9 - "$out/initramfs.cpio.lz4"
stat --format='%s bytes' "$out/initramfs.cpio.lz4"
