#!/usr/bin/env bash
# Disposable AArch64 Linux builder only. Arguments must be trusted local inputs.
set -euo pipefail
here=$(cd -- "$(dirname -- "$0")" && pwd -P)
if [[ ${1:-} != --private ]]; then
    if [[ $# != 3 ]]; then
        echo "usage: $0 MANJARO_ROOT PACKAGE_DIR OMAMOBILE_TREE" >&2
        exit 2
    fi
    cpu=$(awk '/^Cpus_allowed_list:/ {split($2, n, /[-,]/); print n[1]}' /proc/self/status)
    exec sudo -n /usr/bin/env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin LC_ALL=C \
        taskset -c "$cpu" unshare --mount --net --pid --ipc --fork --kill-child \
        --propagation private /bin/bash "$here/run.sh" --private "$@"
fi
shift
# PID 1 still refers to the builder in its original procfs at this point.
[[ $$ == 1 && $(uname -m) == aarch64 ]]
for ns in mnt net pid ipc; do
    current=$(readlink "/proc/self/ns/$ns")
    parent=$(readlink "/proc/1/ns/$ns")
    [[ "$current" != "$parent" ]]
done
links=$(ip -o link show)
[[ "$links" == "1: lo: "*"state DOWN "* && "$links" != *$'\n'* ]]
routes=$(ip -4 route show table all && ip -6 route show table all)
[[ -z "$routes" ]]
lower=$(realpath -e "$1")
packages=$(realpath -e "$2")
oma=$(realpath -e "$3")
[[ "$lower" != / && "$lower" != *[:,]* && "$here" != *[:,]* ]]
[[ "$here" != "$lower" && "$here" != "$lower"/* ]]
grep -qx 'ID="manjaro-arm"' "$lower/usr/lib/os-release"
[[ -d "$lower/var/lib/pacman/local/libmm-glib-1.22.0-1" ]]
pkg=modemmanager-1.22.0-1-aarch64.pkg.tar.xz
digest=13e603ad0697c148edc332a2492c528e267d43ba97ac85c39a9899b7bac3707a
(cd "$packages" && echo "$digest  $pkg" | sha256sum -c -)
scratch=$(mktemp -d "$here/.run.XXXXXXXX")
trap 'rmdir "$scratch"' EXIT
mount -t tmpfs -o size=64m,nosuid,nodev,mode=0700 tmpfs "$scratch"
trap 'umount -R "$scratch" && rmdir "$scratch"' EXIT
root=$scratch/root
mkdir "$root" "$scratch/upper" "$scratch/work"
mount -t overlay -o "nosuid,nodev,lowerdir=$lower,upperdir=$scratch/upper,workdir=$scratch/work" overlay "$root"
for path in proc dev sys tmp run; do
    [[ -d "$root/$path" && ! -L "$root/$path" ]]
done
mount -t proc -o ro,hidepid=2,subset=pid,nosuid,nodev,noexec proc "$root/proc"
mount -t tmpfs -o size=1m,nosuid,noexec tmpfs "$root/dev"
for spec in 'null 3' 'zero 5' 'urandom 9' 'random 8'; do
    read -r name minor <<< "$spec"
    mknod -m 666 "$root/dev/$name" c 1 "$minor"
done
ln -s /proc/self/fd "$root/dev/fd"
for path in sys run; do
    mount -t tmpfs -o ro,size=1m,nosuid,nodev,noexec tmpfs "$root/$path"
done
mount -t tmpfs -o size=64m,nosuid,nodev,mode=0755 tmpfs "$root/tmp"

tree=$root/tmp/cellular
sim=$tree/simulation
mkdir -p "$tree"/{packages,tools} "$sim/mmcli-root"
cp -R "$oma/packages/"{omamobile-mmd,omamobile-modem-sit} "$tree/packages/"
cp "$oma/tools/sit-sim" "$tree/tools/"
cp "$here/../readiness.py" "$sim/"
patch -s --batch --forward --fuzz=0 -r "$sim/rejected" -o "$sim/test_mmd_readiness.py" \
    "$here/../simulation/test_mmd_readiness.py" "$here/mmcli.patch"
tar -xJf "$packages/$pkg" -C "$sim/mmcli-root" usr/bin/mmcli
chmod -R a+rX "$tree"
install -d -m 0700 -o 65534 -g 65534 "$sim/tmp"
echo "Manjaro ARM aarch64, private namespaces, only lo (down), no IPv4/IPv6 routes"
chroot --userspec=65534:65534 --groups=65534 "$root" \
    /usr/bin/setpriv --no-new-privs /usr/bin/env -i PATH=/usr/bin:/bin \
    TMPDIR=/tmp/cellular/simulation/tmp MMD_PRIVATE_DBUS_HIDDEN=1 \
    PYTHONDONTWRITEBYTECODE=1 /usr/bin/python3 /tmp/cellular/simulation/test_mmd_readiness.py
