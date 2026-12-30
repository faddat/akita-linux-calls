# Manjaro Mobile Chat

Chat directly between two devices on the same private network. Share an
invite, check identities and accept the connection. Both people need to
keep Chat open. No login, contact upload or Internet service is required.

| Platform | Client | Build and test |
| --- | --- | --- |
| Manjaro Mobile and desktop Linux | GTK 3, Python and an ARM64 executable | [Linux](linux/) |
| macOS 14+ on Apple Silicon | SwiftUI with a native static library | [Mac](apple/) |
| iPhone and iPad, iOS 17+ | SwiftUI, device and simulator targets | [Apple](apple/), physical devices require signing |
| Android API 26+ on ARM64 | Java, JNI and an Android native library | [Android](android/), disposable debug build |

All four clients use the [same Rust implementation](core/), [commands and
events](API.md) and [build recipe](build/). The [voice lab](../) is a
separate experiment. Text chat does not open a microphone.

## Send a first message

1. Get both devices on a private Wi-Fi network or a direct IPv4 link.
   The network must allow UDP between the devices. A hotspot that isolates
   clients may block the connection. No public port forwarding is needed.
2. On each device select its own address for that network and tap **Start
   sharing**. Leave both apps open. Use loopback only for same-host tests.
3. Share just **one** current invite privately. On the other device paste
   it in Chat and select **Connect**. Avoid sending a request from both
   sides at once. A new start requires a fresh invite.
4. Compare the full peer IDs using a separate trusted channel. Accept only
   the expected peer. The request expires in 60 seconds.
5. Send text up to 4,096 UTF-8 bytes per message. **Delivered** confirms
   arrival at the receiving core. The recipient may not have read it.
   Disconnect ends this conversation. Stop sharing invalidates the invite.

## What stays private

The listener starts only after a user action. This profile binds one
private or link-local IPv4 address. It disables relay use, public endpoint
lookup and port mapping. Each invite contains the listening address and
port, the endpoint ID and a random 16-byte session token. Anyone with the
current invite and network access can request a chat. The same invite
can be used again while sharing. The receiver must approve each session.
Keep invites off public channels and remember that other software can
retain clipboard and keyboard contents.

Iroh carries the `manjaro-mobile/chat/1` protocol over an authenticated
QUIC connection. A single bidirectional stream carries the invitation
check, consent, length-delimited UTF-8 messages and ordered acknowledgments.
The key stays in an app-private directory. No transcript is stored by
the app. Rebooting a RAM-only phone also loses its local identity.
There is no offline mailbox, group chat, cellular integration, multi-hop
routing or emergency service. The network must already exist.

## Test without a phone

Build for the host first using [the core recipe](build/). Pass a trusted
absolute path to the release executable. These checks need only loopback.

```sh
python3 -I -B iroh/chat/tests/peers.py "$HOME/mm-chat-apple/mac/mm-chat"
python3 -I -B -m unittest discover -s iroh/tests -p 'test_chat*.py'
```

The first command tests three independent processes, fresh invitations,
mismatched peers, decline, delivery, Unicode, size limits and reconnect.
Run the same check with `linux/mm-chat` on ARM Linux. The [Apple](apple/)
and [Android](android/) directories describe client tests. An APK link
or iOS compile alone cannot verify local network permissions, radios or
screen behavior on a handset.

The [Swift to Java/JNI test](tests/bridge/) exercises the actual client
bridges and Rust core in two independent processes on a Mac.
