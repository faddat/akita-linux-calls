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

## Optional public relay test

Only run the following command if you agree to contact n0 public relays. The relay service can observe your IP address, temporary endpoint IDs and traffic metadata. Your system resolver may see relay hostname lookups. Both test peers run on this Mac and exchange synthetic messages. No existing account or identity is used.

```sh
python3 -I -B iroh/chat/tests/bridge/run.py "$HOME/mm-chat-apple/mac/libmm_chat.a" --use-public-relays
```

Use a relay-capable archive. The exact flag selects the same relay profile as [the command-line test](../relay.py). The fixture checks that each peer created a separate private relay key, advertised no direct address and supplied an invite matching its ID and configured n0 relay. Self-invites and direct invites must be rejected. A run times out after 120 seconds. There is no fallback to another profile.

## What runs

The Python runner builds these test clients once in a private temporary directory.

- Swift compiles [Bridge.swift](../../apple/Bridge.swift) and [State.swift](../../apple/State.swift) against [mm_chat.h](../../mm_chat.h) and the supplied Rust archive.
- A desktop JVM loads a macOS `libmobile_chat.dylib` built from [bridge.c](../../android/bridge.c) and the same archive. The child calls the original [Bridge.java](../../android/src/org/manjaro/mobile/chat/Bridge.java) with UTF-8 byte arrays. The Java fixture replaces Android framework code. The Swift driver encodes commands and checks events for both clients.

Private pipes carry fixture commands and events to and from the JVM. By default the Rust endpoints exchange chat traffic over IPv4 loopback with dynamically assigned UDP ports. The driver checks each invite's identity, address and port against its ready event before dialing. The default mode requires no external peer, user data, credentials, relay, device or download.

Each run creates two fresh identities. Checks include JNI input size and embedded-NUL rejection, explicit decline, refusal of a wrong peer and pre-consent sends, reconnect and accept, exact two-way UTF-8 delivery and receipt tags, reversed dialing, 4,096-byte messages in each direction, disconnect and shutdown. Diagnostics omit endpoint IDs, relay names, invites, messages and private paths. The temporary directory and keys are removed when the runner exits.
