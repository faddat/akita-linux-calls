#!/usr/bin/env bash
set -euo pipefail

here=$(cd -- "$(dirname -- "$0")" && pwd -P)
if [[ ${1:-} != --inside-private-mount ]]; then
  exec sudo -n unshare --mount --net --propagation private /usr/bin/bash "$0" --inside-private-mount
fi
[[ $(readlink /proc/self/ns/mnt) != $(readlink /proc/1/ns/mnt) ]] || {
  echo 'refusing to run without a private mount namespace' >&2; exit 2;
}
[[ $(readlink /proc/self/ns/net) != $(readlink /proc/1/ns/net) ]] || {
  echo 'refusing to run without a private network namespace' >&2; exit 2;
}
[[ -d /run/dbus ]] || { echo 'expected builder /run/dbus directory' >&2; exit 2; }
mount -t tmpfs -o size=1m,nosuid,nodev,noexec,mode=0755 tmpfs /run/dbus
[[ ! -e /run/dbus/system_bus_socket ]] || { echo 'host D-Bus socket remains visible' >&2; exit 2; }
mkdir -m 0700 -p "$here/tmp"
exec env -i PATH=/usr/bin:/bin TMPDIR="$here/tmp" MMD_PRIVATE_DBUS_HIDDEN=1 \
  PYTHONDONTWRITEBYTECODE=1 /usr/bin/python3 "$here/test_mmd_readiness.py"
