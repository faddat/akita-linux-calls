#!/usr/bin/env bash
# Linux only. Run as an ordinary user on a disposable, merged-/usr builder.
set -euo pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin LC_ALL=C
umask 077
if (( EUID == 0 || $# < 1 || $# > 2 )); then
    echo 'usage (non-root): run-private.sh OMAMOBILE_TREE [MANJARO_ROOT]' >&2
    exit 2
fi
here=$(cd -- "$(dirname -- "$0")" && pwd -P)
tree=$(realpath -e -- "$1")
runtime=/
if (( $# == 2 )); then
    runtime=$(realpath -e -- "$2")
    grep -qx 'ID="manjaro-arm"' "$runtime/usr/lib/os-release"
fi
cpu=$(awk '/^Cpus_allowed_list:/ {split($2, n, /[-,]/); print n[1]}' /proc/self/status)
root=$(mktemp -d "$here/.voice.XXXXXXXX")
trap 'rmdir "$root"' EXIT
parent=()
for ns in mnt net user ipc pid; do
    parent+=("$(readlink "/proc/self/ns/$ns")")
    [[ -n ${parent[-1]} ]]
done
# No re-entry option. Build the root only once inside fresh namespaces.
env -i PATH="$PATH" LC_ALL=C taskset -c "$cpu" timeout --kill-after=5 150 \
    unshare --user --map-root-user --mount --net --ipc --pid --fork --kill-child \
    --propagation private /bin/bash -seu -o pipefail -- \
    "$here" "$tree" "$runtime" "$root" "${parent[@]}" <<'LAB'
here=$1 tree=$2 runtime=$3 root=$4
shift 4
[[ $$ == 1 ]]
for ns in mnt net user ipc pid; do
    current=$(readlink "/proc/self/ns/$ns")
    [[ "$current" != "$1" ]]
    shift
done
links=$(ip -o link show)
[[ "$links" == "1: lo: "*"state DOWN "* && "$links" != *$'\n'* ]]
routes4=$(ip -4 route show table all)
routes6=$(ip -6 route show table all)
[[ -z "$routes4" && -z "$routes6" ]]

mount -t tmpfs -o size=32m,nosuid,nodev,mode=0700 tmpfs "$root"
mkdir -p "$root"/{usr,dev,etc,proc,run,sys,tmp,work,src}
mount -t proc -o ro,nosuid,nodev,noexec,subset=pid proc "$root/proc"
mount --bind "$runtime/usr" "$root/usr"
mount -o remount,bind,ro,nosuid,nodev "$root/usr"
ln -s usr/bin "$root/bin"
ln -s usr/lib "$root/lib"
ln -s usr/lib "$root/lib64"
for name in null urandom; do
    touch "$root/dev/$name"
    mount --bind "/dev/$name" "$root/dev/$name"
done
printf 'root:x:0:0:fixture:/work:/bin/false\n' > "$root/etc/passwd"
printf 'root:x:0:\n' > "$root/etc/group"
tr -d '-' < /proc/sys/kernel/random/uuid > "$root/etc/machine-id"

# Only the pinned sources the fixture needs. Exclude bytecode, device defaults,
# installed services and build artifacts. Hash the private copies before use.
cd "$tree"
files=(tools/sit-sim packages/omamobile-modem-sit/{bin/omamobile-sitd,lib/*.py,version}
       packages/omamobile-mmd/{bin/omamobile-mmd,lib/*.py,test/env.py,version})
cp --parents -- "${files[@]}" "$root/src/"
cd "$root/src"
digest=$(sha256sum -- "${files[@]}" | sha256sum)
if [[ ${digest%% *} != 4b69b8d801cc75c925add17007964f34a836dcb29e7da1d34c3edc82fefd742c ]]; then
    echo 'unexpected Omamobile sources, refusing to start' >&2
    exit 2
fi
cp "$here/check_voice.py" "$root/"
# The namespace's uid 0 maps only to the invoking user. Drop all capabilities
# and prevent privilege gain before launching Python or any service.
exec chroot "$root" /usr/bin/setpriv --bounding-set=-all --no-new-privs \
    /usr/bin/env -i PATH=/usr/bin:/bin LC_ALL=C HOME=/work TMPDIR=/tmp \
    DBUS_SYSTEM_BUS_ADDRESS=unix:path=/work/bus \
    DBUS_SESSION_BUS_ADDRESS=unix:path=/work/bus \
    PYTHONDONTWRITEBYTECODE=1 /usr/bin/python3 -IB /check_voice.py </dev/null
LAB
