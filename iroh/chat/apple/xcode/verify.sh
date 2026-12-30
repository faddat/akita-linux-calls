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
build_generic() {
    local sdk=$1 scheme=$2 configuration=$3 action=$4 platform=iOS
    if [[ "$sdk" == iphonesimulator ]]; then platform="iOS Simulator"; fi
    env -i HOME="$scratch/home" CFFIXED_USER_HOME="$scratch/home" TMPDIR="$scratch/tmp" \
        PATH=/usr/bin:/bin:/usr/sbin:/sbin LANG=en_US.UTF-8 \
        /usr/bin/xcodebuild -project "$project" -scheme "$scheme" -configuration "$configuration" \
        -destination "generic/platform=$platform" -derivedDataPath "$scratch/derived" \
        -sdk "$sdk" -jobs 2 -disableAutomaticPackageResolution -skipPackageUpdates \
        CODE_SIGNING_ALLOWED=NO CODE_SIGNING_REQUIRED=NO CODE_SIGN_IDENTITY= DEVELOPMENT_TEAM= \
        PROVISIONING_PROFILE_SPECIFIER= COMPILER_INDEX_STORE_ENABLE=NO ENABLE_DEBUG_DYLIB=NO \
        SYMROOT="$scratch/products" OBJROOT="$scratch/objects" \
        OTHER_LDFLAGS='$(inherited) -Xlinker -no_adhoc_codesign' "$action"
}
build_generic iphoneos ManjaroMobileChat Release build
build_generic iphonesimulator ManjaroMobileChat Release build
if [[ -f "$project/../Info-Simulator.plist" ]]; then
    test -f "$project/../Sources/InviteScanner.swift"
    python3 -IB - "$scratch/products" "$project/../Sources" <<'PY'
import plistlib
from pathlib import Path
import sys

voice = (Path(sys.argv[2]) / "Voice.swift").is_file()
app = "ManjaroVoiceLab.app" if voice else "ManjaroMobileChat.app"
for sdk in ("iphoneos", "iphonesimulator"):
    path = Path(sys.argv[1]) / ("Release-" + sdk) / app / "Info.plist"
    info = plistlib.loads(path.read_bytes())
    if sdk == "iphoneos":
        if not info.get("NSCameraUsageDescription"):
            sys.exit("Missing camera usage description in the device build")
    elif "NSCameraUsageDescription" in info:
        sys.exit("Unexpected camera usage description in the Simulator build")
    if voice:
        if not info.get("NSMicrophoneUsageDescription") or info.get("CFBundleDisplayName") != "Manjaro Voice Lab":
            sys.exit("Expected Voice Lab with a microphone usage description")
    elif "NSMicrophoneUsageDescription" in info:
        sys.exit("Unexpected microphone permission")
    if any(key in info for key in ("NSPhotoLibraryUsageDescription", "NSPhotoLibraryAddUsageDescription")):
        sys.exit("Unexpected photo library permission")
PY
fi
if [[ -f "$project/xcshareddata/xcschemes/OfflineSmoke.xcscheme" ]]; then
    build_generic iphonesimulator OfflineSmoke Debug build-for-testing
fi
