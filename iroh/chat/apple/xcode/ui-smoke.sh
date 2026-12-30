#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
# Operator-only launch. Never target an existing simulator or a physical device.
set -euo pipefail
umask 077
if [[ $# != 4 || "$1" != --new-simulator || ! "$4" =~ ^iOS-[0-9]+(-[0-9]+)*$ ]]; then
    echo "usage: ui-smoke.sh --new-simulator GENERATED_PROJECT_DIR NEW_BUILD_DIR iOS-MAJOR-MINOR" >&2
    exit 2
fi
project=$(cd "$2" && pwd -P)/ManjaroMobileChat.xcodeproj
if [[ ! -f "$project/xcshareddata/xcschemes/OfflineSmoke.xcscheme" ]]; then
    echo "Generate a separate snapshot with --ui-smoke first." >&2
    exit 1
fi
mkdir "$3"
scratch=$(cd "$3" && pwd -P)
name="Offline Chat Test $(uuidgen)"
id=$(xcrun simctl create "$name" com.apple.CoreSimulator.SimDeviceType.iPhone-15 \
    "com.apple.CoreSimulator.SimRuntime.$4")
if [[ ! "$id" =~ ^[[:xdigit:]]{8}-[[:xdigit:]]{4}-[[:xdigit:]]{4}-[[:xdigit:]]{4}-[[:xdigit:]]{12}$ ]]; then
    echo "Expected a new Simulator ID. Test cancelled." >&2
    exit 1
fi
echo "Created $name. Remove this disposable simulator manually when finished."
/usr/bin/xcodebuild -project "$project" -scheme OfflineSmoke -configuration Debug \
    -sdk iphonesimulator -destination "platform=iOS Simulator,id=$id" \
    -derivedDataPath "$scratch/derived" -resultBundlePath "$scratch/OfflineSmoke.xcresult" \
    -parallel-testing-enabled NO -jobs 2 -disableAutomaticPackageResolution -skipPackageUpdates \
    DEVELOPMENT_TEAM= PROVISIONING_PROFILE_SPECIFIER= MM_SMOKE_UDID="$id" test
