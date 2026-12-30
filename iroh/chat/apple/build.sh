#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
set -euo pipefail
umask 077
voice=0
mac_scan=0
while [[ $# -gt 0 ]]; do
    case "$1" in
        --voice) [[ $voice == 0 ]] || exit 2; voice=1; shift ;;
        --mac-scan) [[ $mac_scan == 0 ]] || exit 2; mac_scan=1; shift ;;
        *) break ;;
    esac
done
if [[ $# != 3 || ! "$1" =~ ^(mac|sim|ios|check|qr-check|host-check|fixture|window-check|window-peer)$ ]]; then
    echo "usage: build.sh [--voice] [--mac-scan] {mac|sim|ios|check|qr-check|host-check|fixture|window-check|window-peer} LIB_ROOT OUTPUT_ROOT" >&2
    exit 2
fi
mode=$1
if [[ "$mac_scan" == 1 && ! "$mode" =~ ^(mac|check|qr-check|window-check)$ ]]; then
    echo "Use --mac-scan with mac, check, qr-check or window-check." >&2
    exit 2
fi
if [[ "$voice" == 1 && ! "$mode" =~ ^(mac|sim|ios|check|host-check|window-peer)$ ]]; then
    echo "Use --voice with mac, sim, ios, check, host-check or window-peer." >&2
    exit 2
fi
libs=$2
if [[ "$libs" != /* ]]; then libs="$PWD/$libs"; fi
mkdir -p "$3"
out=$(cd "$3" && pwd -P)
cd "$(dirname "$0")"
work=$(mktemp -d "$out/.compile.XXXXXXXX")
trap 'rm -rf "$work"' EXIT
export TMPDIR="$work"
sources=(Mark.swift State.swift Bridge.swift Controller.swift InviteQR.swift InviteScanner.swift Pairing.swift Conversation.swift App.swift)
host_sources=(State.swift Bridge.swift Controller.swift)
if [[ "$voice" == 1 ]]; then
    sources+=(Voice.swift VoiceAudio.swift VoiceControls.swift)
    host_sources+=(Voice.swift VoiceAudio.swift)
fi

configure() {
    case "$1" in
        mac) sdk=macosx; triple=arm64-apple-macosx14.0; platform=MacOSX ;;
        sim) sdk=iphonesimulator; triple=arm64-apple-ios17.0-simulator; platform=iPhoneSimulator ;;
        ios) sdk=iphoneos; triple=arm64-apple-ios17.0; platform=iPhoneOS ;;
    esac
    sysroot=$(xcrun --sdk "$sdk" --show-sdk-path)
    swift=(xcrun --sdk "$sdk" swiftc -swift-version 6 -target "$triple" -sdk "$sysroot"
           -module-cache-path "$out/ModuleCache" -parse-as-library
           -import-objc-header ../mm_chat.h)
    if [[ "$voice" == 1 ]]; then swift+=(-DMM_VOICE -Xcc -DMM_VOICE); fi
    if [[ "$mac_scan" == 1 && "$1" == mac ]]; then
        swift+=(-DMM_MAC_SCAN -warnings-as-errors)
    fi
}

if [[ "$mode" == check ]]; then
    for target in sim ios mac; do
        configure "$target"
        "${swift[@]}" -typecheck "${sources[@]}"
    done
    if [[ "$voice" == 1 ]]; then
        xcrun clang -DMM_VOICE -target "$triple" -isysroot "$sysroot" -c tests/Stub.c -o "$work/stub.o"
        "${swift[@]}" "${host_sources[@]}" tests/FakeVoice.swift tests/VoiceTests.swift "$work/stub.o" -o "$work/check"
    else
        xcrun clang -target "$triple" -isysroot "$sysroot" -c tests/Stub.c -o "$work/stub.o"
        "${swift[@]}" State.swift Bridge.swift InviteQR.swift tests/Offline.swift tests/QR.swift "$work/stub.o" -o "$work/check"
    fi
    "$work/check" "$mode"
    if [[ "$mac_scan" == 1 ]]; then
        # The fixture sees only generated video buffers and fake device metadata.
        "${swift[@]}" -DMM_WINDOW_CHECK "${sources[@]}" tests/MacScan.swift "$work/stub.o" -o "$work/scan-check"
        "$work/scan-check"
        echo "Mac camera selection, frame limits and invite checks passed without capture."
    fi
    exit 0
fi
target=$mode
if [[ "$mode" == fixture || "$mode" == host-check || "$mode" == qr-check || "$mode" == window-* ]]; then target=mac; fi
configure "$target"
lib="$libs/$target/libmm_chat.a"
if [[ ! -s "$lib" ]]; then
    echo "Missing $target Rust static library" >&2
    exit 1
fi
if [[ "$voice" == 1 ]] && ! xcrun nm --no-llvm-bc -gU "$lib" 2>/dev/null |
        awk '$NF == "_mm_voice_version" {found=1} END {exit !found}'; then
    echo "Missing mm_voice_version in $target archive. Build the Rust library with --voice." >&2
    exit 1
fi
link=("$lib" -framework CoreFoundation -framework Security -framework SystemConfiguration -framework Foundation -lobjc -liconv -lresolv -framework Network)
if [[ "$mode" == qr-check ]]; then
    "${swift[@]}" State.swift Bridge.swift InviteQR.swift tests/Offline.swift tests/QR.swift "${link[@]}" -o "$work/reader"
    "$work/reader" qr-check
    if [[ "$mac_scan" == 1 ]]; then
        "${swift[@]}" -DMM_WINDOW_CHECK -DMM_SCAN_PIXELS "${sources[@]}" tests/MacScan.swift \
            "${link[@]}" -o "$work/scan-frames"
        "$work/scan-frames"
    fi
    exit 0
fi
if [[ "$mode" == window-* ]]; then
    if [[ "$voice" == 1 ]]; then sources+=(tests/FakeVoice.swift); fi
    "${swift[@]}" -O -DMM_WINDOW_CHECK "${sources[@]}" tests/Window.swift "${link[@]}" -o "$work/window"
    if [[ "$mode" == window-check ]]; then
        python3 -IB tests/windows.py "$work/window"
    else
        # The Android activity test drives this same Mac peer over private pipes.
        [[ ! -e "$out/window-peer" && ! -L "$out/window-peer" ]] || exit 1
        mv "$work/window" "$out/window-peer"
    fi
    exit 0
fi
if [[ "$mode" == host-check ]]; then
    "${swift[@]}" "${host_sources[@]}" tests/Host.swift "${link[@]}" -o "$work/host-check"
    "$work/host-check"
    exit 0
fi
if [[ "$mode" == fixture ]]; then
    "${swift[@]}" State.swift Bridge.swift tests/Loopback.swift "${link[@]}" -o "$work/loopback"
    "$work/loopback"
    exit 0
fi

name='Manjaro Mobile Chat'
exe=ManjaroMobileChat
identifier=org.manjaro.mobilechat
if [[ "$voice" == 1 ]]; then
    name='Manjaro Voice Lab'
    exe=ManjaroVoiceLab
    identifier=org.manjaro.mobilechat.voice
fi
if [[ "$mac_scan" == 1 ]]; then
    name="$name QR"
    identifier="$identifier.scan"
fi
app="$work/$name.app"
dest="$out/$target"
mkdir -p "$dest"
if [[ -e "$dest/$name.app" || -L "$dest/$name.app" ]]; then
    echo "Destination exists. Choose an empty output directory." >&2
    exit 1
fi
if [[ "$target" == mac ]]; then
    info="$app/Contents/Info.plist"
    bin="$app/Contents/MacOS"
else
    info="$app/Info.plist"
    bin="$app"
    if [[ "$target" == ios ]]; then link+=(-Xlinker -no_adhoc_codesign); fi
fi
mkdir -p "$bin"
xcrun --sdk macosx swiftc -module-cache-path "$out/ModuleCache" -parse-as-library \
    Mark.swift tools/Icon.swift -o "$work/icon"
if [[ "$target" == mac ]]; then
    mkdir "$app/Contents/Resources"
    "$work/icon" mac "$app/Contents/Resources"
else
    "$work/icon" ios "$app"
fi
cat > "$info" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>CFBundleIdentifier</key><string>$identifier</string>
<key>CFBundleExecutable</key><string>$exe</string>
<key>CFBundleDisplayName</key><string>$name</string>
<key>CFBundleName</key><string>$name</string>
<key>CFBundleDevelopmentRegion</key><string>en</string>
<key>CFBundlePackageType</key><string>APPL</string>
<key>CFBundleInfoDictionaryVersion</key><string>6.0</string>
<key>CFBundleShortVersionString</key><string>0.1</string>
<key>CFBundleVersion</key><string>1</string>
<key>CFBundleSupportedPlatforms</key><array><string>$platform</string></array>
<key>DTPlatformName</key><string>$sdk</string>
<key>NSLocalNetworkUsageDescription</key>
<string>Connect directly to a person you invite on your local network while Chat is open.</string>
PLIST
if [[ "$voice" == 1 ]]; then
    cat >> "$info" <<'PLIST'
<key>NSMicrophoneUsageDescription</key>
<string>Send your voice during a call you place or answer. Audio travels directly to your chat partner or through an Internet relay.</string>
PLIST
fi
if [[ "$target" == ios || "$mac_scan" == 1 ]]; then
    cat >> "$info" <<'PLIST'
<key>NSCameraUsageDescription</key>
<string>Scan another person’s chat invitation QR code. Chat does not save camera images.</string>
PLIST
fi
if [[ "$target" == mac ]]; then
    cat >> "$info" <<'PLIST'
<key>CFBundleIconFile</key><string>Chat.icns</string><key>NSHighResolutionCapable</key><true/>
<key>LSMinimumSystemVersion</key><string>14.0</string>
<key>NSPrincipalClass</key><string>NSApplication</string>
PLIST
else
    cat >> "$info" <<'PLIST'
<key>CFBundleIcons</key><dict><key>CFBundlePrimaryIcon</key><dict>
<key>CFBundleIconFiles</key><array><string>AppIcon60</string></array>
</dict></dict>
<key>CFBundleIcons~ipad</key><dict><key>CFBundlePrimaryIcon</key><dict>
<key>CFBundleIconFiles</key><array><string>AppIcon76</string><string>AppIcon83</string></array>
</dict></dict>
<key>MinimumOSVersion</key><string>17.0</string>
<key>LSRequiresIPhoneOS</key><true/>
<key>UIDeviceFamily</key><array><integer>1</integer><integer>2</integer></array>
<key>UILaunchScreen</key><dict/>
<key>UIApplicationSceneManifest</key><dict>
<key>UIApplicationSupportsMultipleScenes</key><false/>
</dict>
<key>UISupportedInterfaceOrientations</key><array>
<string>UIInterfaceOrientationPortrait</string>
<string>UIInterfaceOrientationLandscapeLeft</string>
<string>UIInterfaceOrientationLandscapeRight</string></array>
PLIST
fi
echo '</dict></plist>' >> "$info"
plutil -lint -s "$info"
"${swift[@]}" -O -module-name "$exe" "${sources[@]}" "${link[@]}" -o "$bin/$exe"
if [[ "$target" != ios ]]; then
    codesign --force --sign - --timestamp=none "$app"
    codesign --verify --strict "$app"
fi
mv "$app" "$dest/"
echo "Built $target $name.app"
