# Manjaro Mobile Chat

Chat directly between two devices on the same private network. When
they're on different networks, both people can opt into an Internet relay.
Share an invite, check identities and accept the connection. Keep both
apps open. No login or contact upload is required.

| Platform | Client | Build and test |
| --- | --- | --- |
| Manjaro Mobile and desktop Linux | GTK 3, Python and an ARM64 executable | [Linux](linux/) |
| macOS 14+ on Apple Silicon | SwiftUI with a native static library | [Mac](apple/) |
| iPhone and iPad, iOS 17+ | SwiftUI, device and simulator targets | [Xcode project](apple/xcode/), physical devices require signing |
| Android API 26+ on ARM64 | Java, JNI and an Android native library | [Android](android/), disposable debug build |

All four clients use the [same Rust implementation](core/), [commands and
events](API.md) and [build recipe](build/). The [voice lab](../) is a
separate experiment. Text chat does not open a microphone.

<p>
  <img src="../../docs/screens/mobile-local.png" width="23%" alt="Local network sharing">
  <img src="../../docs/screens/mobile-relay.png" width="23%" alt="Opt-in public relay and metadata notice">
  <img src="../../docs/screens/mobile-chat.png" width="23%" alt="Khmer and English chat on the first guest">
  <img src="../../docs/screens/mobile-reply.png" width="23%" alt="The same chat on the second guest">
</p>

These are two [virtual Manjaro phones](../../native/apps/). The local
conversation used their private LAN. The relay image shows the consent
screen. A separate opt-in test exchanged messages between macOS and ARM
Linux through public Iroh relays. The Swift and Java/JNI bridges also
passed loopback and relay tests in two Mac processes. Neither test
establishes app behavior on an iPhone or Android handset.

<img src="../../docs/screens/mac-chat.png" width="720" alt="Manjaro Mobile Chat on macOS, showing sample messages and IDs">

The Mac screenshot uses sample data. In a separate test the SwiftUI
controller connected to the running GTK app on an ARM64 virtual phone
over the [Mac preview link](../../native/apps/#mac-and-one-phone).
The guest declined the first request, accepted the next two and exchanged
English and Khmer messages with delivery receipts in both directions.
The [Apple window test](apple/#build-on-apple-silicon) also exercises
two independent Mac clients over loopback.

The [Android Runtime tests](tests/art/) loaded the debug APK's Java
bridge and native library on ARM64. The APK exchanged messages with
the Linux release and, in a separate test, with the
[Swift bridge on macOS](tests/art/#swift-to-android-runtime). The latter
used the QR build and an isolated test link. Both sides dialed, checked
peer IDs and exchanged Khmer and maximum-size text. The Android activity
and device permissions still need a handset or emulator test.

## Send a first message on a local network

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

## Use a QR image

Select **Show my QR code** on an Apple device or **Show QR** on Manjaro
with qrencode or the optional [Android QR build](android/#optional-qr-support-for-private-testing).
Treat a picture of the QR code like the private invite itself. Use a trusted
local image and remove it when done. There is no camera permission request.

On Android, import the QR image **before** starting in the same mode. On a
Mac or iPhone, [import the image](apple/) while sharing with an empty invite
field. If the image cannot be decoded, paste the original text instead.
Check the invite and tap **Connect** on just one device. Verify the IDs on
both screens before accepting.

## Across networks

With Internet access on both devices, choose **Internet relay** on each,
review the notice and explicitly start the relay. No manual IP selection
is needed. Share one fresh `mmr1.` invite and compare the new relay IDs.
The request, conversation and delivery checks work as above.
Local `mm1.` invites stay local. Failure never changes the mode for you.

This option uses the [Iroh builder](https://docs.rs/iroh/1.7.0/iroh/endpoint/struct.Builder.html)
with n0's configured production relays. There is no public peer lookup or
direct IP dialing in this mode. The relay sees IP addresses, endpoint
IDs, timing and traffic volume. Chat content remains encrypted between the
endpoints. The Internet profile uses its own key and storage location.
If the advertised relay disconnects, start again to get a fresh invite.

## What stays private

The listener starts only after a user action. The default profile binds one
private or link-local IPv4 address. It disables relay use, public endpoint
lookup and port mapping. Each invite contains the listening address and
port or a configured relay URL, the endpoint ID and a random 16-byte
session token. Anyone with the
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

The following test explicitly uses the public relay service. Two local
processes generate disposable identities and exchange synthetic messages.
No application storage is read. The relay receives the metadata described
above. This command is separate from the offline suites.

```sh
python3 -I -B iroh/chat/tests/relay.py --use-public-relays "$HOME/mm-chat-apple/mac/mm-chat"
```
