# Swift to Java/JNI on macOS

This test runs two ARM64 macOS processes with separate Rust endpoints. It exercises the shared chat ABI across the actual Swift and JNI bridges. **This is a desktop test only.** Android, iOS, simulator, UI and activity lifecycle tests remain separate.

Run from the repository root with the trusted macOS polling build of [the chat core](../../build/README.md). Use an Apple Silicon Mac with macOS 14 or newer, Xcode with Swift 6, Python 3, and an arm64 JDK with JNI headers. Tested with JDK 27.

```sh
python3 -I -B iroh/chat/tests/bridge/run.py "$HOME/mm-chat-apple/mac/libmm_chat.a" --repeat 3
```

The default is one run. Set `--jdk /path/to/JDK/Contents/Home` to override the JDK selected by `/usr/libexec/java_home -a arm64`. To build a fresh archive first, use a new directory and the local Cargo cache.

```sh
python3 -I -B iroh/chat/build/build.py "$HOME/mm-chat-apple" --target mac
```

## Synthetic voice on loopback

Use a separate [voice build](../../build/README.md#optional-voice-builds) and add `--voice` to the test. Both processes use the same archive. The runner enables `MM_VOICE` for Swift, its imported C header and the JNI bridge. The bridges require `mm_voice_version() == 1`. Without `--voice`, the test stays text-only even with a voice archive.

```sh
python3 -IB iroh/chat/build/build.py "$HOME/mm-voice-apple" --target mac --voice
python3 -IB iroh/chat/tests/bridge/run.py "$HOME/mm-voice-apple/mac/libmm_chat.a" --voice
```

This uses the LAN profile on IPv4 loopback. Neither process opens a microphone or speaker. Each chat connection gets fresh session handles. The fixture declines one call, answers a new call and waits for both sides to report `active`. Each direction then sends 18 distinct synthetic frames of 320 signed samples at 16 kHz. Both sides must return to `ready` after hangup and deliver the existing chat messages and receipts. Reconnecting reverses the caller and recipient.

The fixture checks session and call IDs, increasing sequence numbers, frame order and a different test signal in each direction. On loopback it requires at least 12 frames each way with exact PCM. It permits datagram loss and rejects duplicate or misdirected samples.

## Optional public relay test

Only run the following command if you agree to contact n0 public relays. The relay service can observe your IP address, temporary endpoint IDs and traffic metadata. Your system resolver may see relay hostname lookups. Both test peers run on this Mac and exchange synthetic messages. No existing account or identity is used.

```sh
python3 -I -B iroh/chat/tests/bridge/run.py "$HOME/mm-chat-apple/mac/libmm_chat.a" --use-public-relays
```

Use a relay-capable archive. The exact flag selects the same relay profile as [the command-line test](../relay.py). The fixture checks that each peer created a separate private relay key, advertised no direct address and supplied an invite matching its ID and configured n0 relay. Self-invites and direct invites must be rejected. A run times out after 120 seconds. There is no fallback to another profile.

To send synthetic call traffic through n0, explicitly opt in to **both** options with a relay voice archive. The same metadata disclosure applies to call timing and traffic volume.

```sh
python3 -IB iroh/chat/tests/bridge/run.py "$HOME/mm-voice-apple/mac/libmm_chat.a" --voice --use-public-relays
```

This profile requests `relay_voice` and omits the LAN `voice` flag. Each relay frame goes through independent IMA ADPCM compression. The fixture requires at least four frames each way. Each decoded frame must differ from the original test pattern and have a signal-to-error ratio of at least 20 dB. This checks the data path without measuring real call quality.

## Optional Internet peer test

The `--peer` option also requires `--use-public-relays`. Use it only if you agree to the public relay contact described above **and** to allowing the two test processes to share IP addresses and try a direct connection after chat consent. Both endpoints run on this Mac. A direct result here tells you about that local pair. Other networks may need the relay.

```sh
python3 -IB iroh/chat/tests/bridge/run.py "$HOME/mm-chat-apple/mac/libmm_chat.a" --use-public-relays --peer
python3 -IB iroh/chat/tests/bridge/run.py "$HOME/mm-voice-apple/mac/libmm_chat.a" --use-public-relays --peer --voice --require-direct
```

The fixture checks the `mmp1.` invitation, relay identity and absence of a direct address in the invitation. The initial consent exchange uses the relay. Each accepted chat allows 30 extra seconds to negotiate a connection. Both endpoints must then report a concrete route within 25 seconds. A `checking` update alone fails. By default, `direct` and `relay` both qualify. Add `--require-direct` to require both sides to report `direct` before testing messages or synthetic calls in each direction.

Path updates can arrive during chat or a call. The test rejects updates before connection, stale peer IDs, repeated routes and unknown route names. Reconnecting resets both observations. Routes can change after the initial check. The voice option uses the same compressed media checks on either route. The total timeout per peer run is 230 seconds.

## What runs

The Python runner builds these test clients once in a private temporary directory.

- Swift compiles [Bridge.swift](../../apple/Bridge.swift) and [State.swift](../../apple/State.swift) against [mm_chat.h](../../mm_chat.h) and the supplied Rust archive.
- A desktop JVM loads a macOS `libmobile_chat.dylib` built from [bridge.c](../../android/bridge.c) and the same archive. The child calls the original [Bridge.java](../../android/src/org/manjaro/mobile/chat/Bridge.java) with UTF-8 byte arrays. The Java fixture replaces Android framework code. The Swift driver encodes commands and checks events for both clients.

Private pipes carry fixture commands and events to and from the JVM. By default the Rust endpoints exchange chat traffic over IPv4 loopback with dynamically assigned UDP ports. The driver checks each invite's identity, address and port against its ready event before dialing. The default mode requires no external peer, user data, credentials, relay, device or download.

Each run creates two fresh identities. Checks include JNI input size and embedded-NUL rejection, explicit decline, refusal of a wrong peer and pre-consent sends, reconnect and accept, exact two-way UTF-8 delivery and receipt tags, reversed dialing, 4,096-byte messages in each direction, disconnect and shutdown. Diagnostics omit endpoint IDs, relay names, invites, messages and private paths. The temporary directory and keys are removed when the runner exits.
