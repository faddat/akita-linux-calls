#!/usr/bin/env bash
set -euo pipefail

# Build the pinned Omamobile package chain in a disposable Manjaro root.
# This script mounts only private procfs and devpts at the chroot's /proc and
# /dev/pts. It never binds host /dev or /sys and never installs or starts a
# service. The isolated devpts is needed for the GNSS bridge's PTY fixture;
# the separate GNSS archive uses the source-built Android Bionic inputs
# documented in rootfs/BUILD-TEST-DEPS.md.
root=${1:?usage: build-arch-chain-in-chroot.sh /path/to/disposable/root}
[[ "$root" == /work/manjaro/rebuild-mobiledata && ! -L "$root" && -d "$root" ]] || {
  echo 'refusing any root except the dedicated disposable build root' >&2; exit 2;
}
[[ "$(realpath -e -- "$root")" == "$root" ]] || {
  echo 'build root path must be canonical' >&2; exit 2;
}
[[ "$(readlink /proc/self/ns/mnt)" != "$(readlink /proc/1/ns/mnt)" ]] || {
  echo 'run inside a private mount namespace' >&2; exit 2;
}
! mountpoint -q "$root" || { echo 'build root must not itself be a mount' >&2; exit 2; }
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
if [[ ! -e "$root/dev/tty" && ! -L "$root/dev/tty" ]]; then
  mknod -m 0666 "$root/dev/tty" c 5 0
fi
for spec in 'null 1:3' 'zero 1:5' 'random 1:8' 'urandom 1:9' 'tty 5:0'; do
  read -r name device <<<"$spec"
  [[ -c "$root/dev/$name" && "$(stat -c '%t:%T' "$root/dev/$name")" == "$device" ]] || {
    echo "unexpected or missing private /dev/$name" >&2; exit 2;
  }
done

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
  PYTHONDONTWRITEBYTECODE=1 \
  SIT_SIM=/home/builder/tools/sit-sim \
  /usr/bin/bash -c '
set -euo pipefail
for package in modem sit mmd; do
  cd "/home/builder/$package"
  for source_tree in bin lib test; do
    if [[ -d $source_tree ]]; then
      find "$source_tree" -type d -name __pycache__ -prune -exec rm -rf {} +
    fi
  done
  printf "==> building %s with its pinned PKGBUILD and tests\n" "$package"
  makepkg --nodeps --noconfirm --force
done
'
