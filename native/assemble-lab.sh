#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
# Assemble a private two-guest laboratory in a disposable ARM64 Linux builder.
set -euo pipefail
umask 077
if [[ $# != 3 || $EUID -eq 0 || $(uname -m) != aarch64 || $(uname -s) != Linux ]]; then
  echo "Run as an unprivileged Linux ARM64 user with sudo: $0 MANJARO KERNEL_BUILD FRESH_DIR" >&2
  exit 1
fi
src=$(dirname "$(realpath "$0")")
base=$(realpath "$1")
build=$(realpath "$2")
out=$(realpath -m "$3")
k=$build/kernel-out
release=$k/include/config/kernel.release
test -s "$k/arch/arm64/boot/Image"
test -s "$release"
test -s "$build/modules/lib/modules/$(cat "$release")/modules.dep"
[[ $base != / && $out != "$base"/* && ! -e $out && ! -L $3 ]]
mkdir -m 700 "$out"
lab=$out/lab
mkdir -m 700 "$lab"
sudo "$src/stage-root.sh" "$base" "$out/stage"
sudo env JOBS="${JOBS:-2}" "$src/pack-root.sh" "$out/stage" "$build" "$lab/root.sqfs"
sudo chown "$(id -u):$(id -g)" "$lab/root.sqfs"
chmod 600 "$lab/root.sqfs"
install -m 600 "$k/arch/arm64/boot/Image" "$lab/Image"
ssh-keygen -q -t ed25519 -N '' -C akita-local-lab -f "$lab/client"
for guest in one two; do
  "$src/build-initramfs.sh" "$lab/root.sqfs" "$release" "$out/$guest" "$lab/client.pub"
  mkdir "$lab/$guest"
  install -m 600 "$out/$guest/"{host.pub,initramfs.cpio.lz4} "$lab/$guest/"
done
cd "$lab"
sha256sum Image root.sqfs client client.pub {one,two}/{host.pub,initramfs.cpio.lz4} > SHA256SUMS
echo "Private lab built in $lab. Keep all keys and images local."
