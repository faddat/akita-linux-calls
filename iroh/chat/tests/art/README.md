# Test the APK on ART with Linux or macOS

This test runs the Android APK’s Java class and native library against a separate ARM64 Linux release of [mm-chat](../../API.md). Both use disposable identities in one private Linux network namespace. Both dial and explicitly accept. The test checks full peer IDs, exact Khmer and emoji text, a 4,096-byte message in each direction, receipt tags, disconnect, reverse dialing and shutdown.

This covers a real Android Runtime (ART), Bionic and JNI call path. It does not start an Android application, exercise the UI, simulate Android app permissions or require a device. It never selects relay mode.

## Build the test class

Start in the repository root with Python 3, a JDK supporting Java 11, and `ANDROID_HOME` set to an installed SDK containing platform 36 and Build Tools 36.0.0. Choose a new private directory outside the repository.

```sh
python3 -I -B iroh/chat/tests/art/build.py "$HOME/mm-art-fixture"
```

The build compiles [JavaPeer](../bridge/JavaPeer.java) against [Bridge](../../android/src/org/manjaro/mobile/chat/Bridge.java). D8 receives only `JavaPeer.class`. The resulting `art-peer.jar` contains one DEX class. At runtime the VM must resolve `Bridge` from the actual APK.

## Test environment

Use an existing disposable ARM64 Linux lab with a working Android 35 ARM64 ART and Bionic installation, normal generated Android linker namespaces, and a compatible launcher. The test includes no operating system image or sandbox provisioning. Use trusted builds and isolate this lab from all accounts, private data and external networks. The runner and both children must share a network namespace with IPv4 loopback up. The runner refuses any additional interface.

The launcher takes the private filesystem directory followed by a program and arguments. It must expose that directory as the child's filesystem, preserve pipes and the supplied Android environment, and execute each child as UID 1000. The Python runner stays outside that filesystem and needs access to the staged files. It expects these entries below Android's standard test location, `/data/local/tmp/mm`.

| Entry | Mode | Contents |
| --- | --- | --- |
| `app.apk` | 0400 | Trusted [debug APK](../../android/README.md) |
| `lib/libmobile_chat.so` | 0400 | Exact `lib/arm64-v8a/libmobile_chat.so` extracted from that APK |
| `art-peer.jar` | 0400 | Fixture built above |
| `mm-chat` | 0700 | [Linux ARM64 executable](../../build/README.md) compatible with this lab |
| `tmp` | 0700 | Private scratch directory |
| `art-test`, `cli-test` | 0700 | Two empty private directories for temporary keys |

All entries belong to the test UID. Start the runner inside the isolated network namespace. Supply the absolute path to your existing launcher, any launcher arguments, and the absolute private filesystem directory last.

```sh
python3 -I -B iroh/chat/tests/art/run.py "$LAB_LAUNCHER" "$LAB_DIRECTORY"
```

The runner checks that the native library matches the APK and validates each invite's full ID, address and port against its ready event before either peer dials. Private pipes carry commands and events. A 75-second deadline bounds the run. Only a fixed result or failure category reaches the terminal. On exit the runner removes the newly generated regular key files after checking their metadata. Discard the disposable test environment after the run, including after an interruption.

## Swift to Android Runtime

The second test uses the Mac and iOS clients’ [Swift bridge](../../apple/Bridge.swift) on an Apple Silicon Mac. The other endpoint runs the same APK, ART fixture and isolated ARM64 environment described above. Each endpoint runs on its own host. Both are bound to loopback. We tested this path with the QR-enabled APK, Android 35 and the macOS 14 deployment target.

Build the Mac fixture with a trusted [Mac static library](../../build/) and Xcode with Swift 6. From the repository root run

```sh
umask 077
mkdir -m 700 "$HOME/mm-swift-test"
(
  cd iroh/chat
  xcrun --sdk macosx swiftc -swift-version 6 -target arm64-apple-macosx14.0 \
    -parse-as-library -import-objc-header mm_chat.h \
    apple/State.swift apple/Bridge.swift tests/art/ApplePeer.swift \
    "$HOME/mm-chat-apple/mac/libmm_chat.a" -framework CoreFoundation \
    -framework Foundation -framework Security -framework SystemConfiguration \
    -lobjc -liconv -lresolv -o "$HOME/mm-swift-test/ApplePeer"
)
```

Place `apple_art.py` and `run.py` together in the ARM lab. Prepare a trusted Mac executable wrapper that starts the following command in that lab's loopback-only namespace. Use a private authenticated channel with binary stdin and stdout, for example SSH with a pinned host key, no terminal and no port forwarding. Disable prompts, banners on stdout, tracing and stream logging. Use only a dedicated disposable lab.

```sh
python3 -IB apple_art.py --android "$LAB_LAUNCHER" "$LAB_DIRECTORY"
```

Supply the wrapper's absolute path as `LAB_WRAPPER`. On the Mac, from the repository root run

```sh
python3 -IB iroh/chat/tests/art/apple_art.py \
  "$HOME/mm-swift-test/ApplePeer" "$LAB_WRAPPER"
```

The two fixtures exchange their current direct invites. Each binds a test socket to the other fixture's temporary port on its own loopback. Both check the address, ID and port before pairing. The pipes carry the invites, test synchronization and opaque Iroh datagrams. The chat code still handles the handshake, consent, text and receipts at each end. This tests a decline, both dialing directions, four deliveries including Khmer and maximum-size text, and shutdown. A local port collision fails the run. Start a fresh run to obtain new ports.

This is an app bridge test. It does not run SwiftUI, open the Android activity, or exercise a real Wi-Fi or cellular link.

## Simulated Wi-Fi

The [Android and Manjaro wireless test](../../../../native/compact/wlan/sim/#android-apk-and-manjaro)
uses the same `art-peer.jar`, APK, native library and runtime launch
settings. It puts the two peers in separate network namespaces on a private
WPA2 link. Build the test archive on Debian ARM64 and use the wireless
runner for that topology. The two loopback runners above remain isolated.
