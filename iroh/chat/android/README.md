# Manjaro Mobile Chat for Android

This foreground Java client links the shared Rust [chat core](../API.md)
through [a small JNI bridge](bridge.c). Its package is
`org.manjaro.mobile.chat`, targeting Android 16 (API 36) on arm64-v8a
with API 26 as the minimum.

**[Host a nearby network](hotspot/)** on an Android 13+ device with
the separate `--hotspot` build. This adds local Wi-Fi hosting with
explicit permission and a second confirmation before starting chat.
With `--qr-camera` the host can scan another device’s chat invite while
sharing. No extra Wi-Fi permissions are added to the ordinary builds.

## Build offline

Start in this directory with Python 3, a JDK (tested with 27), a host C
compiler and an installed Android SDK containing platform 36, Build Tools
36.0.0 and NDK 28.2.13676358. Set `ANDROID_HOME` to your SDK root.
Supply the [Android Rust archive](../build/README.md) built for
`aarch64-linux-android` against [the shared ABI](../mm_chat.h).
Choose a private output directory outside the source tree. The script creates
it with mode 0700 if absent.

```sh
python3 -I -B build-offline.py --output "$HOME/mm-chat-apks" \
    --library "$HOME/mm-chat-android/android/libmm_chat.a"
```

Each run creates a separate `debug-*` directory with a signed
`manjaro-mobile-chat.apk` and matching `manjaro-mobile-chat-tests.apk`.
Both pass signature and 16 KiB ZIP alignment checks before the script prints
their SHA-256 digests. The script generates a disposable debug key and
removes its temporary directory on exit. Each run has a different signer,
so a later build cannot update the first one in place. Removing the app
deletes its local and relay identities. These debuggable APKs are for disposable testing.
The script does not install anything.

## Optional foreground voice calls

Build the Android Rust archive with the [core builder](../build/README.md)
and its `--voice` flag. Then opt in separately here.

```sh
python3 -I -B build-offline.py --output "$HOME/mm-chat-voice-apks" \
    --library "$HOME/mm-chat-voice/android/libmm_chat.a" --voice
```

**Manjaro Mobile Chat Voice** installs separately as `org.manjaro.mobile.chat.voice`.
It has its own permissions and fresh identities. Compare the new IDs.
The test package is `org.manjaro.mobile.chat.voice.tests`, with the same
fully qualified runner classes shown below. The builder checks for
`mm_voice_version` and the bridge requires version 1 at startup. QR options
can be combined with voice. Only `--voice` declares `RECORD_AUDIO`.

1. Choose **Local network** or a [relay test](../VOICE.md#test-across-networks).
   For the test, both people must choose **Allow test calls over relay**
   before tapping **Start Internet relay**. This choice clears when sharing
   stops. Connect and compare both full IDs. Text chat also works when
   only one person has voice enabled.
2. Use a headset. Tap **Call** or **Answer** to authorize your microphone
   for this call. Grant mic access if prompted. The app opens audio only
   after both people agree. **Cancel call**, **Decline** and denying permission
   leave chat open. If you cancel immediately, wait for the call to clear.
3. **Mute** stops outgoing audio and releases capture. **Unmute** waits for
   acknowledgement before restarting it. **End call** keeps chat open.
   If call control fails, sharing stops to protect the microphone.

After five seconds without incoming frames, a note suggests your friend may
be muted. The call stays open and the note disappears when audio returns.

Keep the app in the foreground. An active call keeps the screen awake.
Pausing the app, losing audio focus or mic access, or disconnecting ends
the call. Calls never resume by themselves. The app leaves Android’s audio
routing and volume unchanged.
It buffers audio briefly in memory without saving or logging it. This
[voice experiment](../VOICE.md) cannot dial phones or emergency services.

## Optional QR support for private testing

The standard build omits QR controls and ZXing. The optional build uses
[ZXing Core 3.6.0](https://github.com/zxing/zxing/releases/tag/zxing-3.6.0)
from [Maven Central](https://repo.maven.apache.org/maven2/com/google/zxing/core/3.6.0/core-3.6.0.jar).
Supply that JAR separately. The build never downloads a dependency.
It checks the exact 630,132-byte file and SHA-256 before using a private
copy for Java tests, compilation and the app DEX. The expected digest is
`79f35eddfe9d72b3a0c84324a712d6fd4c14263e34cff15cb2ab1f3fad6e5392`.

```sh
python3 -I -B build-offline.py --output "$HOME/mm-chat-qr-test" \
    --library "$HOME/mm-chat-android/android/libmm_chat.a" \
    --zxing-core "$HOME/deps/core-3.6.0.jar"
```

Use this combined build for private tests. ZXing uses the Apache License
2.0 and the project uses GPL-2.0-only. Review [Apache’s compatibility
guidance](https://www.apache.org/licenses/GPL-compatibility.html) before
considering redistribution. No ZXing binary is included in this repository.

### Optional live scanner

Add `--qr-camera` to the QR build to include **Scan QR**. This option
requires the same verified ZXing JAR. It uses Android's
[Camera2 API](https://developer.android.com/reference/android/hardware/camera2/CameraDevice)
without an account, Play services or another dependency.

```sh
python3 -I -B build-offline.py --output "$HOME/mm-chat-scanner-test" \
    --library "$HOME/mm-chat-android/android/libmm_chat.a" \
    --zxing-core "$HOME/deps/core-3.6.0.jar" --qr-camera
```

1. Have your friend display their invite and keep sharing. Select the
   matching mode on the receiving phone before starting.
2. Tap **Scan QR**. Allow camera access if prompted. Hold one complete code
   steady in the monochrome rear-camera preview. Two consecutive matching
   readings are required. Tap **Cancel** to close the scanner at any time.
3. After a match, check the selected mode and address. Tap **Start sharing**
   or **Start Internet relay**, then **Connect**. A scan alone never starts
   sharing, dials a peer or accepts an incoming request.

Only the scanner variant declares `CAMERA`. Camera hardware and autofocus
are optional. The scanner is a private activity. It reads luminance from
a single [YUV stream](https://developer.android.com/reference/android/media/ImageReader)
for both preview and decoding. Frames stay in memory. The scanner saves no
photos, writes no logs and sends no frames to any service. It closes on
cancel, success, rotation, backgrounding, lost preview or timeout. A scan
can run for up to 90 seconds. To retry, tap **Scan QR** again.
If access is denied or no compatible rear camera is available, use
**Import QR image** or paste a privately received invite instead.

### Invite by saved QR image

1. The person sharing an invite starts their chosen mode and taps **Show QR**.
   Keep the screen private and stay in the app. The code contains the same
   invitation as **Copy invite**.
2. On the receiving phone, select the same mode **before starting**. Tap
   **Import QR image** and use the
   [system picker](https://developer.android.com/training/data-storage/shared/documents-files)
   to choose a local photo of the other screen. If sharing is already on,
   stop first. Leaving an active session for the picker would end sharing.
   Returning from the picker, including after cancellation, checks the
   selected IP against a fresh address list. If the address disappeared,
   **Start sharing** stays disabled until you select another address.
3. Check the mode and local address. For a relay call test, recheck
   **Allow test calls over relay** after returning from the picker. Leaving
   the app can clear this choice. Tap **Start sharing** or **Start Internet
   relay** to fill an empty invite field. Then tap **Connect** and compare
   the full identities as usual. Importing alone opens no endpoint. Use
   **Remove invite** or change modes to discard a selection before starting.

Choose one clear JPEG or PNG with just one visible code. The picker requests
local files. The reader requires a known length up to 6 MiB, dimensions of
64–4,608 pixels per side and up to 13 million pixels. It downsamples before
QR detection. Multiple detected codes, split codes, malformed or wrong-mode
invites and stale results are rejected. Picker requests expire in two minutes
and decoding has a 15-second deadline. The Rust core performs definitive
peer ID, address and configured-relay checks when you tap **Connect**.

Import uses a temporary read grant. It does not request camera or storage
permissions, keep URI access, save a copy, log contents or put the code on
the clipboard. The original photo remains with its owner. Use a trusted
image provider and consider whether that provider syncs photos elsewhere.

## Connect

**Local network** is the default. Select a private Wi-Fi, Ethernet or USB
address. Refresh after changing links. Loopback is for peers on the same
device. Choose **Start sharing** on each device.

**Internet relay** is optional. Both people must choose it explicitly.
An Internet connection is required. The app first explains that n0’s public
relay sees your IP address, relay endpoint ID, traffic timing and volume.
Message content remains end-to-end encrypted. Leave **Try a direct connection**
off and choose **Start Internet relay** for a relay-only share. The active
mode appears in the header and the invite screen names the relay. Losing
the relay in this mode ends sharing. Starting again takes a new action.

For [Internet peer mode](../PEER.md), enable **Try a direct connection**
on both devices. Only do this with someone you trust with your public and
local IP addresses. The direct route may still fall back to the relay.
Use **Start Internet peer mode** and a new `mmp1.` invite. Both Internet
modes share the same ID and need no address selection. When receiving
a QR invite, choose the mode before scanning or importing. Re-enable
the direct option and any **Allow test calls** choice on return, then
start. Look for **Route · Direct**, **Route · Relay** or **Route · Checking…**
in the conversation. The label can change during a chat or call.

1. One person taps **Copy invite** and passes it privately to the other
   person, who pastes it and taps **Connect**. **Keep this app visible.**
   Switching to another full-screen app ends sharing and expires the copied
   invite. If you use another app to send it, open both apps in split screen
   before starting and keep Chat visible. Otherwise use the other device’s
   invite or the optional QR flow. Both people must use the same mode.
2. Compare both full IDs over a separate trusted channel. The recipient can
   accept or decline. The caller confirms the IDs before opening the chat.
   **Delivered** means the peer core acknowledged receipt.
3. **End chat** clears messages and returns to the same listener. **Stop**
   ends sharing and resets the mode to Local network.

Only the current session's latest 100 messages are shown in memory.
The two identities stay in separate app-owned 0700 directories, `mm-chat`
and `mm-chat-relay`, below Android's no-backup directory. Copying an invite
places it on the system clipboard with the sensitive-content hint.
Treat that clipboard and the keyboard as trusted. The default and
image-import variants request network and network-state permissions only.
The live scanner variant adds camera access after an explicit tap.

## Tests

`--host-tests` in place of `--library ...` checks the state machine, UTF-8
and the JNI boundary using two independent host-only mocks. It also
checks profile isolation, local address retention, unavailable link
handling, startup fields and relay invite limits with synthetic values.
`--check-only` additionally compiles Android resources, Java, DEX and
the AArch64 JNI objects. Neither mode signs an APK.
Host checks also exercise emulator restrictions, nonempty directories
and symlink rejection in a disposable build workspace. Both APKs exclude
the host mocks and checks. No automatic test contacts a public relay.

Add `--voice` to exercise call consent, quick cancellation, crossing calls,
late permissions, session changes, delayed frames behind text, incoming
audio gaps, mute acknowledgement, partial IO, interruption and restart
with synthetic PCM. `--check-only` also compiles
the Activity with `tests/SyntheticVoice.java` replacing the Android device
adapter, separately from the APK. Neither test uses real audio. Test
permission prompts, focus, routing, echo and latency on authorized hardware
before relying on calls.

Supply `--zxing-core` to either test mode for additional synthetic checks.
They cover LAN and relay encoding, rotation, repeated codes, image bounds,
wrong-mode rejection, one-shot field filling and stale picker callbacks.
These checks use host memory only. Android picker behavior, real image
providers and camera photos of physical screens need separate testing.

Add `--qr-camera` with `--zxing-core` to test synthetic live frames in both
modes. The checks cover blank frames, duplicate or mixed codes,
buffer offsets, row padding, crop bounds, pixel stride, four orientations,
permission denial, stale callbacks, cancellation, restart and timeout.
No test opens a camera. Test permission prompts, focus, rotation, cancellation
and the preview on an authorized device before relying on live scanning.

### Activity and Mac window on the desktop

The [Robolectric test](../tests/activity/) runs the Android activity
against a SwiftUI window on an Apple Silicon Mac. It exercises picker
cancellation, loss of the selected network, QR exchange in both
directions, both dial directions, receipts and a foreground restart.
Use the [ART test](../tests/art/) to check the APK’s packaged JNI path.
Neither check requires ADB or a connected phone.

### Optional setup screen test

The test APK has a separate instrumentation component
`org.manjaro.mobile.chat.tests/org.manjaro.mobile.chat.UiSmoke`.
Use only a **fresh disposable Android 35 Google APIs ARM64 emulator**
with a visible, unlocked screen, the matching debug APK pair and no
accounts or private data. Run this first, before using the app or the
loopback runner. Instrumentation interrupts the target app even when a
runner subsequently refuses to proceed.

Select the component in your instrumentation harness and explicitly supply
the string argument `fixture=fresh-arm64-avd`. Apply a 60-second external
timeout. Success requires `ui=PASS`, `phase=complete` and Android `RESULT_OK`.
`ui=REFUSED` indicates an opt-in, target or clean-storage check failed.
The runner accepts only the `ranchu`, `sdk_gphone64_arm64`, `emu64a`
Android 15 build family. These checks use Android build metadata. They
cannot establish that an emulator is disposable. Never target a phone.

Before launching the Activity, the runner checks directory metadata in
the app's normal and device-protected storage. It refuses prior contents,
unexpected directories and symlinks. It never reads or removes an identity.
The runner launches the real setup screen, selects loopback, refreshes the
address list, checks selection persistence and switches to **Internet relay**
to verify the privacy and consent text. It then returns to **Local network**.
It checks whether the QR import control is present for the chosen build.

These are in-process view clicks with foreground and visibility checks.
The runner never presses either start button, opens the picker or camera,
touches the clipboard or connects to a peer. It makes no installation or
permission changes. Touch gestures, real image selection and connections
need separate tests.

### Optional native loopback test

The loopback instrumentation runner is
`org.manjaro.mobile.chat.tests/org.manjaro.mobile.chat.Smoke`. Its APK
contains a second copy of the Rust library with a distinct native library
name, private globals and a separate JNI class. The app and test each
export only their four JNI methods. The runner exercises both cores in
the same process using two fresh private directories and IPv4 loopback.

The test checks ID matching, refusal, redial, acceptance, two-way Unicode
text, the 4,096-byte limit, delivery acknowledgements, disconnect, identity
continuity, invite rotation and reconnect. It then removes the test keys.
Require `loopback=PASS`, `phase=complete` and Android `RESULT_OK`.
Instrumentation interrupts the target app. Use a disposable test environment
with a matching pair and a 100-second external timeout. This checks the
native chat path. UI gestures and links between devices need separate tests.
