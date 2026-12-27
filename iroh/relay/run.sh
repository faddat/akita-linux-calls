#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-only
# Run in a *new* rootless network namespace. All rules die with that namespace.
set -eu
if [ "$#" -ne 3 ]; then
    echo 'Usage: run.sh AKITA_IROH AKITA_IROH_RELAY_TEST IROH_RELAY' >&2
    exit 2
fi
here=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
exec env -i PATH="$PATH" TMPDIR="$PWD" PYTHONPATH="$here/../transport/tests" \
    unshare --user --map-root-user --net -- sh -eu -c '
        umask 077
        ip link set dev lo up
        python3 -B "$PYTHONPATH/loopback.py" "$2"
        # Both endpoints bind only IPv4 loopback. Make TCP reachable while
        # prohibiting all IPv4 UDP, including packets destined for 127/8.
        ip -4 rule add priority 1000 lookup local
        ip -4 rule del priority 0
        ip -4 rule add priority 1 ipproto udp prohibit
        exec python3 -B -u "$@"
    ' sh "$here/fallback.py" "$@"
