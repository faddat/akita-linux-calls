#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
# Cross-compile from Apple Silicon without changing the installed Rust toolchain.
set -euo pipefail
umask 077
die() { printf '%s\n' "$*" >&2; exit 1; }
[[ $# == 1 && -n $1 ]] || die "Usage: $0 SCRATCH_DIRECTORY"
here=$(cd "$(dirname "$0")" && pwd -P)
mkdir -p "$1"
cd "$1"
work=$(pwd -P)
target=aarch64-unknown-linux-musl
host=aarch64-apple-darwin
version=1.98.1
[[ $(rustc -vV) == *"host: $host"* && $(rustc --version) == "rustc $version "* ]] ||
    die "Select Rust $version ($host) before running this build."
linker=$(rustc --print sysroot)/lib/rustlib/$host/bin/rust-lld
[[ -x $linker ]] || die "Missing rust-lld in host toolchain"
export CARGO_HOME="$work/cargo" CARGO_TARGET_DIR="$work/target" TMPDIR="$work/tmp"
export ZIG_GLOBAL_CACHE_DIR="$work/global-cache" ZIG_LOCAL_CACHE_DIR="$work/local-cache"
export CLANG_MODULE_CACHE_PATH="$work/clang-cache"
mkdir -p "$TMPDIR"

fetch() {
    local name=$1 url=$2 expected=$3
    if [[ ! -f $name ]]; then
        [[ ${CARGO_NET_OFFLINE:-false} != true ]] || die "Offline and missing $name"
        curl -q --fail --show-error --silent --location --proto '=https' --retry 3 \
            "$url" -o "$name.part"
        printf '%s  %s\n' "$expected" "$name.part" | shasum -a 256 -c -
        mv "$name.part" "$name"
    else
        printf '%s  %s\n' "$expected" "$name" | shasum -a 256 -c -
    fi
}
std=rust-std-$version-$target
zig=zig-aarch64-macos-0.15.2
fetch "$std.tar.xz" "https://static.rust-lang.org/dist/2026-09-03/$std.tar.xz" \
    7e0ad2e67817f224b7a6331e48d6397303fc050edaccf81784ed786ffddc884a
fetch "$zig.tar.xz" "https://ziglang.org/download/0.15.2/$zig.tar.xz" \
    3cc2bab367e185cdfb27501c4b30b1b0653c28d9f73df8dc91488e66ece5fa6b
if [[ ! -d $std ]]; then
    dir=$(mktemp -d "$TMPDIR/extract.XXXXXXXX")
    tar xf "$std.tar.xz" -C "$dir" --strip-components=2 "$std/rust-std-$target/lib"
    mv "$dir" "$std"
fi
if [[ ! -d $zig ]]; then
    dir=$(mktemp -d "$TMPDIR/extract.XXXXXXXX")
    tar xf "$zig.tar.xz" -C "$dir" --strip-components=1
    mv "$dir" "$zig"
fi

# Target-only CC/AR. Host build scripts and proc macros still use the Mac SDK.
unset RUSTFLAGS CFLAGS CXXFLAGS
export AKITA_ZIG="$work/$zig/zig"
export CC_aarch64_unknown_linux_musl="$here/zig-cc.sh"
export AR_aarch64_unknown_linux_musl="$here/zig-ar.sh"
export CARGO_TARGET_AARCH64_UNKNOWN_LINUX_MUSL_LINKER="$linker"
export CARGO_PROFILE_RELEASE_STRIP=symbols CARGO_PROFILE_RELEASE_OPT_LEVEL=2
# Cargo's encoded form also works when the scratch path contains spaces.
printf -v CARGO_ENCODED_RUSTFLAGS '%s\037%s\037%s\037%s' \
    "--sysroot=$work/$std" -Clink-self-contained=yes -Ctarget-feature=+crt-static \
    "--remap-path-prefix=$work=/build"
export CARGO_ENCODED_RUSTFLAGS
cargo build --manifest-path "$here/../transport/Cargo.toml" --locked \
    --target "$target" --release --bin akita-iroh --jobs "${JOBS:-6}"
bin=$CARGO_TARGET_DIR/$target/release/akita-iroh
kind=$(file -b "$bin")
[[ $kind == 'ELF 64-bit LSB '*aarch64*'statically linked'* ]] || die "Unexpected output: $kind"
install -m 755 "$bin" akita-iroh.new
mv -f akita-iroh.new akita-iroh
printf '%s\n' "$kind"
shasum -a 256 "$work/akita-iroh"
