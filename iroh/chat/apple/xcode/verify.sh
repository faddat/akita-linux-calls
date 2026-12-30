#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
# Build the generated iOS target against generic SDKs, with no provisioning.
set -euo pipefail
umask 077
if [[ $# != 2 ]]; then
    echo "usage: verify.sh GENERATED_PROJECT_DIR NEW_BUILD_DIR" >&2
    exit 2
fi
project=$(cd "$1" && pwd -P)/ManjaroMobileChat.xcodeproj
test -f "$project/project.pbxproj"
mkdir "$2"
scratch=$(cd "$2" && pwd -P)
mkdir "$scratch/home" "$scratch/tmp"
for sdk in iphoneos iphonesimulator; do
    platform=iOS
    if [[ "$sdk" == iphonesimulator ]]; then platform="iOS Simulator"; fi
    env -i HOME="$scratch/home" CFFIXED_USER_HOME="$scratch/home" TMPDIR="$scratch/tmp" \
        PATH=/usr/bin:/bin:/usr/sbin:/sbin LANG=en_US.UTF-8 \
        /usr/bin/xcodebuild -project "$project" -scheme ManjaroMobileChat -configuration Release \
        -destination "generic/platform=$platform" -derivedDataPath "$scratch/derived" \
        -sdk "$sdk" -jobs 2 -disableAutomaticPackageResolution -skipPackageUpdates \
        CODE_SIGNING_ALLOWED=NO CODE_SIGNING_REQUIRED=NO CODE_SIGN_IDENTITY= DEVELOPMENT_TEAM= \
        PROVISIONING_PROFILE_SPECIFIER= COMPILER_INDEX_STORE_ENABLE=NO \
        SYMROOT="$scratch/products" OBJROOT="$scratch/objects" \
        OTHER_LDFLAGS='$(inherited) -Xlinker -no_adhoc_codesign' build
done
