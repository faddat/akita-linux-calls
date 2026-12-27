#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
# cc-rs passes a Clang target triple. Zig expects its own target spelling.
set -eu
args=()
for arg in "$@"; do
    [[ $arg == --target=aarch64-unknown-linux-musl ]] || args+=("$arg")
done
exec "$AKITA_ZIG" cc -target aarch64-linux-musl "${args[@]}"
