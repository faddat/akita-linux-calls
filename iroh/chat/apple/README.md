# Manjaro Mobile Chat for Apple platforms

This SwiftUI client uses the [shared chat API](../API.md) and its [C header](../mm_chat.h).
The Mac, iPhone and iPad builds use the same state machine. One foreground
conversation runs at a time. **Local** is the default. **Internet relay**
requires explicit selection and a separate start action. There is no
discovery service, background receiver or saved message history.

For a personal iPhone or iPad build, follow the [Xcode project and
device setup guide](xcode/README.md). It creates an editable local project
and leaves team selection and signing to you.

## Build on Apple Silicon

Use a Mac with Xcode, Swift 6 and the macOS, iOS and iOS Simulator SDKs.
Prepare the matching Rust static libraries in a private directory under
`mac/libmm_chat.a`, `ios/libmm_chat.a` and `sim/libmm_chat.a`. Keep the
device and simulator archives separate even though both are arm64.
Internet relay requires archives implementing the relay profile. A
successful link alone cannot establish support for this JSON extension.

From this directory, set `LIBS` to the directory containing those folders.
Use a new private output directory for the local build.

```sh
umask 077
OUT=$(mktemp -d)
./build.sh check "$LIBS" "$OUT"
./build.sh host-check "$LIBS" "$OUT"
./build.sh fixture "$LIBS" "$OUT"
./build.sh mac "$LIBS" "$OUT"
./build.sh sim "$LIBS" "$OUT"
./build.sh ios "$LIBS" "$OUT"
```

| Target | Output under `$OUT` | Platform | Signing |
| --- | --- | --- | --- |
| `mac` | `mac/Manjaro Mobile Chat.app` | macOS 14+, arm64 | Local ad hoc |
| `sim` | `sim/Manjaro Mobile Chat.app` | iOS Simulator 17+, arm64 | Local ad hoc |
| `ios` | `ios/Manjaro Mobile Chat.app` | iOS 17+, arm64 | Unsigned device build |

The device build cannot be installed as produced. The recipe uses no signing
identities, developer account, provisioning profiles or downloads. It never
installs or launches a GUI. It refuses to replace an existing app. Leave
`ModuleCache` in place between builds or choose a new output directory.

- `check` type-checks the three UI targets and runs a native Swift test with
  a stub C ABI. It needs no Rust archives and opens no sockets. It covers
  consent, full-ID checks, mismatched peers, address restrictions, directory
  permissions, text limits, delivery tags, queue limits and cleanup. The
  synthetic relay checks cover the exact start payload, identity separation,
  profile and hostname checks, invite boundaries and relay failure events.
- `host-check` links the actual Mac library and verifies that selecting the
  relay leaves the endpoint stopped. It opens no sockets or windows.
- `fixture` uses the actual Mac library and two command-line processes, each
  bound to `127.0.0.1` on an ephemeral UDP port. They exchange their ephemeral
  IDs and invite through private pipes. The checks cover decline, reconnect,
  consent, multiline Unicode text, receipts in both directions and disconnect.
  Temporary identities live only in the private build scratch. Only a fixed
  result is printed by the fixture. No simulator or live account is needed.

## Chat without internet

1. Connect both devices to the same private Wi-Fi or wired network. The
   access point must permit traffic between clients. A router with no WAN
   connection is enough. A direct Ethernet or USB Ethernet link with
   compatible IPv4 addresses also works as a transport. The app never
   configures interfaces or routes.
2. Leave **Local** selected. Select each device's **own** local address.
   On the Mac, match the
   `enN` interface and address to Wi-Fi or Ethernet in Network settings.
   Use refresh after changing networks. Only up interfaces with private
   IPv4 or usable IPv4 link-local addresses appear alongside loopback.
   Loopback only reaches a separate endpoint on the same machine with a
   different identity. For a local test use the fixture above.
3. Choose **Start sharing** on both devices and allow local network access
   if prompted. If the permission is unavailable, check Local Network in
   Privacy & Security. Keep the apps in the foreground.
4. One person privately copies or shares their invite. On iOS, use the
   share sheet while keeping Chat open. The other person pastes it and
   chooses **Connect**. If Chat went into the background, start sharing
   again and get a fresh invite. Avoid public clipboards and group shares.
5. Compare all 64 characters of each ID through a separate trusted channel.
   The display groups them into four lines of sixteen digits. **Copy** on
   an ID removes the visual spacing. The recipient can accept or decline
   the exact requesting ID within 60 seconds. **Compare IDs** remains
   available in the conversation.
6. Send plain text of up to 4096 UTF-8 bytes. **Delivered** means the
   peer's app acknowledged receipt. It says nothing about who has read it.
   **Disconnect** clears the conversation and returns to listening with
   the current invite. **Stop sharing** closes the endpoint and invalidates
   that invite. Moving to the background also ends sharing.

## Optional Internet relay

Both devices need Internet access. The **n0 public relay** can see your
IP address and chat ID, plus traffic timing and volume. Message content
is encrypted. Consider that exposure before starting. Selection alone
sends no relay requests. A local network failure never switches modes.

1. Stop any current endpoint, choose **Internet relay** on both devices,
   review the notice and choose **Start Internet relay**. No local IP
   selection is needed. The client sends only the start type, the relay
   profile and a private directory to the core.
2. Check that **Internet relay** and the relay hostname appear. Exchange
   the new relay invite privately and paste it on the other device. A local
   invite cannot be used in relay mode. Compare both full relay IDs over
   a separate trusted channel, even if you previously compared local IDs.
3. Consent, delivery and disconnect work as in a local chat. Disconnect
   returns to listening on the relay. Choose **Stop sharing** to leave the
   relay. If the relay cannot be reached or the connection is lost, the
   client stops sharing and returns to the local default. To try again,
   select and start the relay explicitly.

The offline checks simulate relay events. The optional loopback fixture
uses only direct mode. Neither test contacts the public relay.

## Private data

The app keeps the local identity in `ManjaroMobileChat` and the separate
relay identity in `ManjaroMobileChatRelay` under Application Support. Each
mode creates its own mode-0700 directory on start. The app checks ownership
and permissions, rejects symlinks
and requests exclusion from system backups before starting the Rust core.
The core creates a mode-0600 identity file in each. Keep both directories
private and out of any third-party backup or sync system.

Up to 500 messages stay in memory. The app writes no transcript or message
logs. System keyboards, clipboard history, screenshots and share destinations
are outside its control. Copying an ID or invite explicitly places it on
the system clipboard. The iOS copy action requests a local-only clipboard
entry that expires after two minutes. The Mac uses its general pasteboard.
