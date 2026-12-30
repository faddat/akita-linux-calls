# APK Bridge on ART and Linux on loopback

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
