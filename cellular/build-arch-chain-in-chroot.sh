#!/usr/bin/env bash
set -euo pipefail

# Build the pinned Omamobile package chain in a disposable Manjaro root.
# This script mounts only private procfs and devpts at the chroot's /proc and
# /dev/pts. It never binds host /dev or /sys and never installs or starts a
# service. The isolated devpts is needed for the GNSS bridge's PTY fixture.
root=${1:?usage: build-arch-chain-in-chroot.sh /path/to/disposable/root}
[[ -d "$root/home/builder" && -d "$root/dev" && -d "$root/proc" ]]

# makepkg and bash process substitution need /dev/fd. Keep this link inside
# the disposable root; the procfs mounted below backs the target path.
if [[ ! -e "$root/dev/fd" && ! -L "$root/dev/fd" ]]; then
  ln -s /proc/self/fd "$root/dev/fd"
fi
mkdir -p "$root/dev/pts"
if [[ ! -e "$root/dev/ptmx" && ! -L "$root/dev/ptmx" ]]; then
  ln -s pts/ptmx "$root/dev/ptmx"
fi

proc_mounted=0
devpts_mounted=0
cleanup() {
  if (( devpts_mounted )); then
    umount "$root/dev/pts"
  fi
  if (( proc_mounted )); then
    umount "$root/proc"
  fi
}
trap cleanup EXIT INT TERM
mount -t proc -o ro,hidepid=2,nosuid,nodev,noexec proc "$root/proc"
proc_mounted=1
mount -t devpts -o newinstance,nosuid,noexec,mode=0666,ptmxmode=0666 devpts "$root/dev/pts"
devpts_mounted=1

chroot --userspec=builder:builder "$root" /usr/bin/env \
  HOME=/home/builder \
  XDG_CACHE_HOME=/home/builder/.cache \
  TMPDIR=/home/builder/tmp \
  SIT_SIM=/home/builder/tools/sit-sim \
  /usr/bin/bash -c '
set -euo pipefail
for package in gnss modem sit mmd; do
  cd "/home/builder/$package"
  printf "==> building %s with its pinned PKGBUILD and tests\n" "$package"
  makepkg --nodeps --noconfirm
done
'
