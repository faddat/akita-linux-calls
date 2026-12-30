# Run Manjaro Mobile Chat on your own iPhone or iPad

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

The generator copies the current seven Swift sources, the C bridge header
and both local archives. It renders the existing app icon and creates
`ManjaroMobileChat.xcodeproj` with one app target. The target links the
correct library for each SDK. There are no package downloads, account
settings, signing steps or embedded identity files in the generator.

This directory is an editable snapshot. Changes in the original checkout
do not automatically update it. To refresh the snapshot, generate a new
folder and reapply your local settings. The generator refuses to replace
an existing destination.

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
Simulator or installs anything. Both Release apps are unsigned. Only a
signed run on your own hardware can validate installation and device
permissions. Keep generated projects and logs outside version control.
