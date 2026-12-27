#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-only
set -eu
umask 077
[ "$(id -u)" != 0 ] || { echo 'Run as an unprivileged Linux user.' >&2; exit 2; }
[ "$#" = 1 ] || { echo 'usage: test-bearer.sh PATH_TO_SIT_LIB' >&2; exit 2; }
here=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
cpu=$(python3 -I -c 'import os; print(min(os.sched_getaffinity(0)))')
exec env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin LC_ALL=C.UTF-8 \
    taskset -c "$cpu" timeout -k 5 75 unshare --user --map-root-user --net \
    --mount --propagation private --pid --fork --kill-child --mount-proc \
    python3 -IBu "$here/lab.py" "$1"
