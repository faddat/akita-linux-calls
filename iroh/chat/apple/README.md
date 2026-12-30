# Manjaro Mobile Chat for Apple platforms

This SwiftUI client uses the [shared chat API](../API.md) and its [C header](../mm_chat.h).
The Mac, iPhone and iPad builds use the same state machine. Only one direct,
foreground conversation runs at a time. There is no discovery service,
background receiver or message history.

## Build on Apple Silicon

Use a Mac with Xcode, Swift 6 and the macOS, iOS and iOS Simulator SDKs.
Prepare the matching Rust static libraries in a private directory under
`mac/libmm_chat.a`, `ios/libmm_chat.a` and `sim/libmm_chat.a`. Keep the
device and simulator archives separate even though both are arm64.

From this directory, set `LIBS` to the directory containing those folders.
Use a new private output directory for the local build.

```sh
umask 077
OUT=$(mktemp -d)
./build.sh check "$LIBS" "$OUT"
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
  permissions, text limits, delivery tags, queue limits and cleanup.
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
2. Select each device's **own** local address. On the Mac, match the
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

## Private data

The app creates a mode-0700 `ManjaroMobileChat` folder in its Application
Support directory. It checks ownership and permissions, rejects symlinks
and requests exclusion from system backups before starting the Rust core.
The core creates its mode-0600 identity file there. Keep that directory
private and out of any third-party backup or sync system.

Up to 500 messages stay in memory. The app writes no transcript or message
logs. System keyboards, clipboard history, screenshots and share destinations
are outside its control. Copying an ID or invite explicitly places it on
the system clipboard. The iOS copy action requests a local-only clipboard
entry that expires after two minutes. The Mac uses its general pasteboard.
