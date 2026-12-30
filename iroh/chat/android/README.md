# Manjaro Mobile Chat for Android

This foreground Java client links the shared Rust [chat core](../API.md)
through [a small JNI bridge](bridge.c). Its package is
`org.manjaro.mobile.chat`, targeting Android 16 (API 36) on arm64-v8a
with API 26 as the minimum.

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

## Connect

**Local network** is the default. Select a private Wi-Fi, Ethernet or USB
address. Refresh after changing links. Loopback is for peers on the same
device. Choose **Start sharing** on each device.

**Internet relay** is optional. Both people must choose it explicitly.
An Internet connection is required. The app first explains that n0’s public
relay sees your IP address, relay endpoint ID, traffic timing and volume.
Message content remains end-to-end encrypted. Only **Start Internet relay**
initiates the connection. This mode uses a separate identity and needs no
local address selection. The active mode appears in the header, and the
invite screen names the relay. Loss of the relay ends the session. Starting
again takes a new explicit action.

1. One person taps **Copy invite** and passes it privately to the other
   person, who pastes it and taps **Connect**. Keep the app visible.
   Backgrounding stops the endpoint and expires the invite. Invites from
   one mode cannot be used in the other.
2. Compare both full IDs over a separate trusted channel. The recipient can
   accept or decline. The caller confirms the IDs before opening the chat.
   **Delivered** means the peer core acknowledged receipt.
3. **End chat** clears messages and returns to the same listener. **Stop**
   ends sharing and resets the mode to Local network.

Only the current session's latest 100 messages are shown in memory.
The two identities stay in separate app-owned 0700 directories, `mm-chat`
and `mm-chat-relay`, below Android's no-backup directory. Copying an invite
places it on the system clipboard with the sensitive-content hint.
Treat that clipboard and the keyboard as trusted. The app requests network
and network-state permissions only.

## Tests

`--host-tests` in place of `--library ...` checks the state machine, UTF-8
and the JNI boundary using two independent host-only mocks. It also
checks profile isolation, startup fields, relay invite limits and failure
handling with synthetic values. `--check-only` additionally compiles Android
resources, Java, DEX and the AArch64 JNI objects. Neither mode signs an APK.
Both APKs exclude the mocks. No automatic test contacts a public relay.

The optional instrumentation runner is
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
