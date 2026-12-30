# Android activity and Mac window on one computer

A SwiftUI window and an Android activity each generate a real invite QR.
Android imports the Mac PNG through a test document provider. The Mac
reads the QR bitmap from Android’s dialog as a PNG through the app’s
reader. Neither side receives a text copy of the other invite. Each app
has its own Rust Iroh endpoint on IPv4 loopback.

## Run on Apple Silicon

Use a logged-in Mac graphical session, Xcode with Swift 6, Python 3.11+,
a native arm64 JDK 21 and the Android SDK with platform 36 and Build Tools
36.0.0. Start at the repository root. Choose ordinary ASCII paths without
colons. Allow about 2 GB for the optional test dependencies and scratch.

1. Build the [Mac Rust archive](../../build/) and set `LIBS` to its parent
   directory above `mac/libmm_chat.a`.
2. Set `JAVA_HOME` to the JDK home and `ANDROID_HOME` to the Android SDK.
3. Download the pinned fixtures into a **new private directory**. Only this
   step needs the Internet. It retrieves about 412 MB from Maven Central
   and Google's Android Maven repository. It verifies the size and SHA-256
   of every file against [the dependency list](dependencies.txt).
4. Build the [private Android QR variant](../../android/#optional-qr-support-for-private-testing)
   using `"$FIXTURES/core-3.6.0.jar"`. Set `APK` to the full path of
   `manjaro-mobile-chat.apk`. Keep the combined build local.

```sh
umask 077
FIXTURES="$HOME/mm-activity-fixtures"
python3 -IB iroh/chat/tests/activity/fixtures.py "$FIXTURES"
```

With all inputs prepared, run the test offline. Set `--repeat` from 1 to 10.

```sh
python3 -IB iroh/chat/tests/activity/run.py \
  --deps "$FIXTURES" --libs "$LIBS" --apk "$APK" \
  --jdk "$JAVA_HOME" --sdk "$ANDROID_HOME" --repeat 3
```

For the [optional Android scanner](../../android/#optional-live-scanner),
point `APK` at that variant and add `--qr-camera` to the same command.
This uses a simulated permission denial and Cancel on the real scanner
activity. It then converts the Mac's PNG to a padded, rotated luminance
plane. Two synthetic frames must pass the app's decoder and stability
gate before the test delivers the simulated result to the main activity.
The invite must remain pending until the test taps **Connect**.
No camera is opened and no real permission is granted.

For the [Nearby hotspot build](../../android/hotspot/), add `--hotspot`.
Include `--voice` and `--qr-camera` when the APK uses those options. A
separate test process supplies synthetic adapter snapshots, a hotspot
reservation and a mock chat start. It exercises denial and grant, checks
the selected address, decodes the Wi-Fi join QR and checks cleanup on
revocation, backgrounding and adapter changes. The camera variant injects
synthetic frames into the in-place scanner. Only the subsequent Mac and
Android pairing test uses a real loopback chat connection. Neither test
creates a Wi-Fi network.

The test rechecks each dependency before loading it. It compiles the
Android activity and Java/JNI sources from this checkout, then compares
the generated resources and manifest byte for byte with those entries in
the supplied APK. It uses the generated resources. To exercise the DEX
bridge and native code **from the APK**, run the separate [Android Runtime
test](../art/). Matching resources alone cannot establish matching code.

## What passes

- Android shows the relay notice without starting the relay. When the
  simulated file picker closes, the selected network stays selected. If
  that address disappeared, sharing stays disabled until a new choice.
- Android reads the Mac code by image import or the simulated scan,
  marks the test clipboard item as sensitive and decodes its own displayed QR.
  The Mac declines the first request and uses the image from Android
  to dial back. Both clients initiate and accept connections and check
  peer IDs.
- The two peers confirm four deliveries including Khmer, a line break
  and a 4,096-byte message in each direction. Each disconnect clears the
  chat. Stopping and restarting preserves the local ID and rotates the
  invite. No relay identity is created.
- The test uses two temporary homes. A private pipe carries setup data
  and synchronization markers. The chat itself uses Iroh. A 90-second
  timeout ends the test process group. No real phone, ADB, public relay,
  system clipboard or user account is needed.

## Silent calls

Use [voice-enabled libraries](../../build/#optional-voice-builds), a
matching private [Android build](../../android/#optional-foreground-voice-calls)
with `--voice --zxing-core` and the same dependencies as above.

```sh
python3 -IB iroh/chat/tests/activity/run.py --voice \
  --deps "$FIXTURES" --libs "$VOICE_LIBS" --apk "$VOICE_APK" \
  --jdk "$JAVA_HOME" --sdk "$ANDROID_HOME" --repeat 2
```

First, an isolated Android activity checks the relay call opt-in with
the transport replaced by a mock. It checks the exact start request,
consent reset on stop or mode change, the separate microphone prompt
and a stale Answer button pressed after a different call rings.
This test must never load the JNI bridge or start audio.

Each local repetition then runs two fresh processes. The simulated Android permission
dialog first denies access followed by a grant in settings, then in the
other run grants access at the prompt. Both paths check that a quick
cancellation preserves the draft, that a declined call stays silent and
that two accepted calls exchange known test frames. The test checks
one-way mute and recovery, text during a call, stopping on loss of focus
and a fresh conversation after restart. Audio adapters are fixtures.

## Limits

The Android side uses Robolectric 4.18.1 with API 35 and native graphics on
the Mac. In the import test its simulated document provider opens one temporary PNG. The
isolated test JVM allows Robolectric to transfer the Java file descriptor.
The standard filesystem shadow reports mode 0777 and UID zero. For the
two temporary identity paths, the test reads the real host permissions
without following the final symlink and maps the temporary directory
owner to the simulated app UID. The production app keeps its checks.

The Mac side runs the same offscreen [SwiftUI controller test](../../apple/tests/Window.swift)
used by `window-check`. Widget actions on Android and controller actions on
macOS do not establish real touch, OS permission dialogs, the system
picker, iOS behavior, camera scanning or radio operation.
