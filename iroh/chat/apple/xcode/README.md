# Run Manjaro Mobile Chat in Xcode

If you already have a generated project, keep its folder together and skip
to **Run on your device** below. The unsigned app from the [command-line
build](../README.md) cannot be installed directly.

## Generate the project

Use an Apple Silicon Mac with Python 3, Xcode with Swift 6 and the iOS SDKs.
Use matching arm64 builds of the [Rust chat core](../../core/) and C header
from this checkout. The library directory must contain both files below.

- `ios/libmm_chat.a` for iPhones and iPads
- `sim/libmm_chat.a` for Apple Silicon Simulator

From `iroh/chat/apple`, set `LIBS` to the private library directory. Pick a
new local folder outside this checkout. For example, with `LIBS` set, run

```sh
PROJECT="$HOME/ManjaroMobileChat"
python3 xcode/generate.py "$LIBS" "$PROJECT"
```

The generator copies the current Swift sources, the C bridge header
and both local archives. It renders the existing app icon and creates
`ManjaroMobileChat.xcodeproj` with one app target. The target links the
correct library for each SDK. There are no package downloads, account
settings, signing steps or embedded identity files in the generator.

This directory is an editable snapshot. Changes in the original checkout
do not automatically update it. To refresh the snapshot, generate a new
folder and reapply your local settings. The generator refuses to replace
an existing destination.

The device target uses `Info.plist` with a camera purpose string for
**Scan QR**. The Simulator uses `Info-Simulator.plist` and excludes the
live scanner. Keep both files in the project. Camera access is optional
and requested only when you choose **Scan QR** on an iPhone or iPad.
The standard project has no microphone or photo library permission.

## Optional Voice Lab

For [foreground calls](../README.md#optional-voice-lab), use a **different**
project folder and the two iOS archives built with `--voice`.

```sh
PROJECT="$HOME/ManjaroVoiceLab"
python3 xcode/generate.py --voice "$VOICE_LIBS" "$PROJECT"
```

The project and scheme remain **ManjaroMobileChat**. The installed app
is **Manjaro Voice Lab** and its product is `ManjaroVoiceLab.app`. Choose
a distinct bundle ID for this app to keep both installations and their
identities separate. The generator enables `MM_VOICE` in Debug and Release
and includes a microphone purpose string in both platform plists.
Only **Call** or **Answer** can request microphone access. Voice is
available in **Local** chats. Use the current project and libraries on
both sides for [opt-in relay tests](../../VOICE.md#test-across-networks).
There is no background audio mode or photo library permission.

## Run on your device

1. Open `ManjaroMobileChat.xcodeproj` in Xcode. In the project navigator,
   select the project, then the **ManjaroMobileChat** app target.
2. In **Signing & Capabilities**, replace the example bundle identifier
   with a unique identifier under your control. Keep that identifier stable
   for future updates so the app can keep its private identity directory.
3. Choose your own development team and enable **Automatically manage
   signing**. If the team is missing, use Xcode's account settings to add
   your own Apple Account. Keep the account, certificates, profiles and
   team settings on your Mac. This step can require Internet access.
4. Connect your own iPhone or iPad running iOS or iPadOS 17 or later.
   Select it as the run destination for the **ManjaroMobileChat** scheme.
   Complete device trust and Developer Mode prompts on your device if
   requested. Confirm you intend to install the app before running it.
5. Choose **Product → Run**. For a local chat, allow local network access
   when prompted. Follow the [pairing instructions](../README.md#chat-without-internet).
   The app starts in local mode. Public relay use requires a separate opt-in.

If Xcode reports missing or incompatible device support, check that your
Xcode installation includes the components for your device's OS. The
generic SDK build below can succeed even if local device support or
Simulator runtimes are unavailable.

## Check both SDKs offline

From `iroh/chat/apple`, choose a new disposable build directory.

```sh
xcode/verify.sh "$PROJECT" "$PROJECT-build"
```

This invokes `xcodebuild` for generic iOS and iOS Simulator destinations
with `CODE_SIGNING_ALLOWED=NO`, no team or profile, and a private build
home and derived data directory. It never launches the app, starts a
Simulator or installs anything. It checks the two Release apps for the
expected camera and audio permission keys. Both apps are unsigned. Only a
signed run on your own hardware can validate installation and device
permissions. Keep generated projects and logs outside version control.

## Optional offline UI smoke test

The default project has only the app target. For a separate test snapshot,
run these commands from `iroh/chat/apple` with Python 3.9 or newer.

```sh
QA="$HOME/ManjaroChatQA"
python3 xcode/generate.py --ui-smoke "$LIBS" "$QA"
xcode/verify.sh "$QA" "$QA-build"
```

Verification builds both Release apps and compiles the **OfflineSmoke** UI
test against the generic arm64 iOS Simulator SDK. It does not execute the
test. This is enough to check the project on a build host without Simulator
access. No team, provisioning profile or Apple Account is needed.

### Run the UI test on a fresh simulator

Only run this step if you want Xcode to create and launch a new disposable
simulator. Use an installed iOS 17+ runtime that supports iPhone 15.
From `xcrun simctl list runtimes`, take the suffix of the runtime identifier,
for example `iOS-27-0`. The SDK version may differ from the runtime version.
Choose a new build directory for every run.

```sh
xcode/ui-smoke.sh --new-simulator "$QA" "$QA-run" iOS-27-0
```

The script creates a fresh simulator, pins the destination to its UUID,
and disables parallel clones. It accepts no existing device or simulator
ID. The test checks the simulator UUID before launching the app. Use the
script for each run. A normal **Product → Test** has no matching UUID.
Do not sign in or put personal data on the disposable simulator.

The test checks that **Local** is selected initially, selects **Internet
relay**, enables **Try a direct connection** and checks that going back
to **Local** clears the choice. It verifies all three start buttons
without pressing them. It never starts sharing, sends messages,
opens a file picker or contacts a relay. Results are in
`OfflineSmoke.xcresult` under the run directory. No simulator is reset or
removed automatically. After testing, remove only the newly created
**Offline Chat Test** simulator named by the script using Xcode’s
**Window → Devices and Simulators → Simulators**.
