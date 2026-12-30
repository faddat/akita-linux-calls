#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
# Private tools for one virtual handset and this Mac. No app signing identity needed.
set -euo pipefail
umask 077
ulimit -c 0
if [[ $# -lt 2 || $# -gt 3 || $1 != /* || $2 != /* || ( $# == 3 && ${3:-} != --silent-calls ) ]]; then
    echo "Usage: $0 /trusted/mac/libmm_chat.a /new/private/output [--silent-calls]" >&2
    exit 2
fi
[[ $(uname -s) == Darwin && $(uname -m) == arm64 && -s "$1" && -f "$1" && ! -L "$1" ]]
lib=$1
out=$2
cd "$(dirname "$0")/../../.."
mkdir -m 700 "$out"
cache=$(mktemp -d "$out/.modules.XXXXXXXX")
trap 'rm -rf -- "$cache"' EXIT
sdk=$(xcrun --sdk macosx --show-sdk-path)
build() {
    local name=$1
    shift
    xcrun --sdk macosx swiftc -swift-version 6 -warnings-as-errors -O \
        -target arm64-apple-macosx14.0 -sdk "$sdk" -parse-as-library -module-cache-path "$cache" \
        -import-objc-header iroh/chat/mm_chat.h \
        iroh/chat/apple/State.swift iroh/chat/apple/Bridge.swift "$@" \
        "$lib" -framework CoreFoundation -framework Security -framework SystemConfiguration \
        -framework Foundation -lobjc -liconv -lresolv -framework Network -o "$out/$name"
    chmod 700 "$out/$name"
    codesign --verify --strict "$out/$name"
}
build read-invite iroh/chat/apple/InviteQR.swift native/compact/desk/ReadInvite.swift
if [[ $# == 3 ]]; then
    build ApplePeerVoice -DMM_VOICE -Xcc -DMM_VOICE iroh/chat/tests/art/ApplePeer.swift
else
    build ApplePeerText iroh/chat/tests/art/ApplePeer.swift
fi
