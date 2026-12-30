# Manjaro Mobile Chat for Apple platforms

This SwiftUI client uses the [shared chat API](../API.md) and its [C header](../mm_chat.h).
The Mac, iPhone and iPad builds use the same state machine. One foreground
conversation runs at a time. **Local** is the default. **Internet relay**
requires explicit selection and a separate start action. There is no
discovery service, background receiver or saved message history.

For a personal iPhone or iPad build, follow the [Xcode project and
device setup guide](xcode/README.md). It creates an editable local project
and leaves team selection and signing to you.

<p>
  <img src="../../../docs/screens/mac-chat.png" width="49%" alt="Mac conversation in Khmer and English with a delivery receipt">
  <img src="../../../docs/screens/mac-relay.png" width="49%" alt="Mac relay options and privacy notice before sharing">
</p>

These views use sample messages and fictional IDs in the Mac app's
SwiftUI layout. The tests below run separate endpoints with temporary IDs.

## Build on Apple Silicon

Use a Mac with Xcode, Swift 6 and the macOS, iOS and iOS Simulator SDKs.
Prepare the matching Rust static libraries in a private directory under
`mac/libmm_chat.a`, `ios/libmm_chat.a` and `sim/libmm_chat.a`. Keep the
device and simulator archives separate even though both are arm64.
Use matching archives for the `relay` and `peer` Internet profiles. A
successful link alone cannot establish support for this JSON extension.

From this directory, set `LIBS` to the directory containing those folders.
Use a new private output directory for the local build.

```sh
umask 077
OUT=$(mktemp -d)
./build.sh check "$LIBS" "$OUT"
./build.sh host-check "$LIBS" "$OUT"
./build.sh fixture "$LIBS" "$OUT"
./build.sh window-check "$LIBS" "$OUT"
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
  It also renders QR codes, decodes PNG data and checks size limits,
  invite validation and session changes with synthetic scanner results.
  Live scan tests cover cancellation, duplicate codes, repeated callbacks,
  changed sessions and existing text. They never open a camera.
- `./build.sh qr-check "$LIBS" "$OUT"` links the current Mac static library.
  It reads generated PNGs through both the software reader and the app’s
  default detector. It checks exact local and relay invite round trips
  and rejects blank images, two different codes and two identical codes.
  No live invite, file picker, camera or endpoint is needed.
- `host-check` links the actual Mac library and verifies that selecting the
  relay leaves the endpoint stopped. It opens no sockets or windows.
- `fixture` uses the actual Mac library and two command-line processes, each
  bound to `127.0.0.1` on an ephemeral UDP port. They exchange their ephemeral
  IDs and invite through private pipes. The checks cover decline, reconnect,
  consent, multiline Unicode text, receipts in both directions and disconnect.
  Temporary identities live only in the private build scratch. Only a fixed
  result is printed by the fixture. No simulator or live account is needed.
- `window-check` needs Python 3 and a macOS graphical session. It renders
  two offscreen SwiftUI windows with separate temporary homes and real
  loopback endpoints. It drives each app's controller through a decline,
  two connections and four confirmed deliveries, including a 4,096-byte
  message. Stopping and restarting sharing must keep the same local ID,
  issue a new invite and leave the relay identity uncreated. No screenshots
  or invites are saved. This exercises the Swift 6 event timer as well as
  the Rust library. It does not automate pointer clicks or iPhone lifecycle
  events.

The [Android activity test](../tests/activity/) uses `window-peer` to
build the same Mac test window and exchange QR images with Android
running under Robolectric. Both peers must decode the other app’s PNG
and confirm real chat delivery. The test harness launches the peer for you.

## Optional Voice Lab

**Manjaro Voice Lab** is a separate foreground experiment for two people
using Iroh. It cannot call telephone numbers or emergency
services. The standard build omits the microphone permission and voice
sources. Voice Lab uses a separate bundle ID and separate local and relay
identity folders. Compare both new IDs even if you have chatted before.

From this directory, use a fresh private output directory. Prepare the
[Rust build prerequisites](../build/) first. Skip the library build if
you already have matching voice archives and set `VOICE_LIBS` accordingly.

```sh
umask 077
OUT=$(mktemp -d)
VOICE_LIBS="$OUT/libraries"
./build.sh --voice check /unused "$OUT"
python3 -IB tests/VoiceProject.py
python3 ../build/build.py --voice "$VOICE_LIBS" --target mac ios sim
./build.sh --voice host-check "$VOICE_LIBS" "$OUT"
./build.sh --voice mac "$VOICE_LIBS" "$OUT"
./build.sh --voice sim "$VOICE_LIBS" "$OUT"
./build.sh --voice ios "$VOICE_LIBS" "$OUT"
```

The output is `Manjaro Voice Lab.app` in each platform folder. The same
signing rules apply as above. The build checks for the voice ABI export.
The app verifies version 1 before starting voice. Use current archives on
both sides for relay tests. See the
[Xcode guide](xcode/README.md#optional-voice-lab) for a personal iPhone build.

1. Use a headset. Start a [local chat](#chat-without-internet) or run a
   [relay test](../VOICE.md#test-across-networks). For the test, both people
   enable **Allow test calls over relay** before starting **Internet relay**.
   The switch resets when sharing stops. Verify both full IDs and wait for
   **Call**. With a text client or the relay switch off, you can still chat.
2. Choose **Call** on one side. The other person can **Answer** or
   **Decline**. Only Call and Answer can request
   [microphone access](https://developer.apple.com/documentation/avfaudio/avaudioapplication/requestrecordpermission%28completionhandler%3A%29).
   Denial leaves chat available. Audio starts only after both people agree.
3. **Mute** drops queued capture and stops sending microphone frames.
   The microphone stays open and its system indicator may remain visible.
   Playback continues. **Unmute** waits for confirmation before sending
   fresh frames. **End call** releases the audio devices and keeps chat open.
4. Keep both apps active. An interruption, device change or leaving the
   foreground can end a call. Calls never restart automatically. Moving
   the app to the background also ends sharing. If call control fails,
   restart sharing and exchange a new invite.

After five seconds without a valid incoming frame, the call shows **No
incoming audio**. The other person may have muted their microphone.
The call stays connected and the hint clears when frames resume.
Separate checks stop local audio if capture or playback callbacks stall
for a second or the app interface stops responding for two seconds.

During an active call on iPhone or iPad, Voice Lab temporarily disables
the [idle timer](https://developer.apple.com/documentation/uikit/uiapplication/isidletimerdisabled)
to keep microphone status and **End call** visible. It restores the prior
setting on stop. Locking the device manually still ends the call.

The app uses [Audio Queue Services](https://developer.apple.com/documentation/audiotoolbox/audio-queue-services)
for 16 kHz mono PCM. It holds only short in-memory queues and saves no
audio. Speech quality, device routing and permission dialogs need testing
on the intended hardware. There is no app-level echo cancellation.

`--voice check` type-checks all three platforms and exercises permission
races, calls, interruptions, mute, missing audio, stalled callbacks,
foreground responsiveness and bounded PCM buffers using a fake
device. `VoiceProject.py` checks the generated target settings in memory.
`--voice host-check` checks the real Mac library. None of these checks
opens a microphone, speaker, window or network endpoint. The separate
`--voice window-peer` test build uses fixed synthetic frames for the
Android activity fixture. The fake is excluded from both real apps.

## Chat without internet

1. Connect both devices to the same private Wi-Fi or wired network. The
   access point must permit traffic between clients. A router with no WAN
   connection is enough. A direct Ethernet or USB Ethernet link with
   compatible IPv4 addresses also works as a transport. The app never
   configures interfaces or routes.
2. Leave **Local** selected. Select each device's **own** local address.
   On the Mac, match the
   `enN` interface and address to Wi-Fi or Ethernet in Network settings.
   Use **Refresh addresses** after changing networks. An iPhone or iPad
   needs an active interface with a private or usable link-local IPv4
   address. If **Start sharing** is disabled, join the same Wi-Fi network
   or connect Ethernet, then refresh. Only the Mac and Simulator offer
   loopback for tests with a second endpoint on the same host.
3. Choose **Start sharing** on both devices and allow local network access
   if prompted. If the permission is unavailable, check Local Network in
   Privacy & Security. Keep the apps in the foreground.
4. One person privately shares their invite. On iOS, use **Share** or
   [show a QR code](#exchange-an-invite-by-qr-code) while keeping Chat
   open. **Copy** uses the local clipboard. Switching to another app to
   send the copy can put Chat in the background and invalidate the invite.
   The recipient can copy an invite before starting their own session,
   then paste it in Chat and choose **Connect**. If Chat went into the
   background, start sharing again and exchange a fresh invite. Avoid
   public clipboards and group shares.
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

## Exchange an invite by QR code

On Apple silicon, try the [Mac app with a virtual Manjaro phone](../../../native/compact/desk/#mac-and-one-virtual-phone).
That launcher reads the guest display and gives you a special loopback
invite for the Mac. On two devices sharing a real network, use the
ordinary QR code as described below.

1. Start sharing on both devices in the same mode. Choose **Show my QR
   code** to display your current invite. Only show it to the intended
   person. Choose **Hide my QR code** to put it away.
2. On an iPhone or iPad, choose **Scan QR** under **Join a chat** while
   the invite field is empty. Grant camera access if you want to scan,
   then point the rear camera at one code. Choose **Cancel** to close
   the preview. If you decline access or the camera is unavailable, you
   can still import an image or paste the invitation.
3. To use an existing image, choose **Import QR image** and select
   one PNG, JPEG or HEIC file. If the field contains text, **Clear**
   it first. Use a clear image containing
   exactly one QR code, at most 8 MiB, 13 megapixels and 4,608 pixels on
   either side. Crop an oversized picture before importing it.
4. Review the filled invite, then choose **Connect** when ready. Scanning
   and file import never dial a peer or switch modes. The app checks the
   invitation format and mode. The core checks the actual key and allowed
   destination on connection. Compare both full IDs before accepting.
   If recognition is unavailable, paste the private invite instead.

Only **Scan QR** requests camera access. The live scanner uses
[AVFoundation QR metadata](https://developer.apple.com/documentation/avfoundation/avcapturemetadataoutput)
on the device. It saves no images, sends no camera data and requests no
microphone or photo library access. Leaving the scanner closes the camera.
Sending the iPhone or iPad app to the background also ends sharing. The
standard Mac and Simulator apps support image import and paste without
requesting camera permission.

The app uses Apple’s file picker and processes the selected image in
memory. If Vision is unavailable or detects no QR code, a local software
reader checks the same thumbnail. Any detection of multiple codes stops
the import. Keep the original file private. Your file provider may retain or
sync it. Stopping sharing clears the invite field and displayed code.

### Optional Mac camera

Use the Mac's built-in camera to read a private code from the screen of
a phone running Manjaro. This is useful when that phone can display a QR
code but has no working camera or shared clipboard.

Build the optional version in the same private output directory as the
standard app. Each QR build has a separate bundle identifier and its own
camera permission. Use the same text libraries as above and a voice-enabled
library for the last command.

```sh
./build.sh --mac-scan check "$LIBS" "$OUT"
./build.sh --mac-scan qr-check "$LIBS" "$OUT"
./build.sh --mac-scan window-check "$LIBS" "$OUT"
./build.sh --mac-scan mac "$LIBS" "$OUT"
./build.sh --voice --mac-scan mac "$VOICE_LIBS" "$OUT"
```

1. Quit older copies of Chat. Open **Manjaro Mobile Chat QR** or
   **Manjaro Voice Lab QR**. Choose the same connection mode and start
   sharing on both devices. On the phone choose **Show QR**.
2. With an empty invite field on the Mac, choose **Scan QR**. Allow
   [camera access](https://developer.apple.com/documentation/avfoundation/requesting-authorization-to-capture-and-save-media)
   only if you want to scan. Check the name on the **Use** button before
   starting the preview. If it is unexpected, cancel and paste instead.
3. Hold the phone screen in the preview with just one code visible.
   The scanner stops after a read, cancellation, an interruption, loss
   of focus or 30 seconds. Check the filled invite before choosing
   **Connect**. Compare both complete IDs before accepting.

The app requires a single available video device reporting a built-in
wide-angle camera. It filters out reported Continuity, virtual transport,
unavailable and audio-capable inputs. It checks the selected device
again before capture. Device reports cannot prove the physical source.
When QR metadata is unavailable, a local decoder examines at most four
frames per second, each no larger than 1280 × 720. The scanner discards
late frames. It does not record video or request microphone access.

The checks above use synthetic device reports, generated video buffers,
stub sessions and offscreen windows. A test decoded one QR frame and
rejected an ambiguous pair without opening a camera. The permission
prompt and scanning a physical screen still need a hardware test.

## Optional Internet relay

For [Internet peer mode](../PEER.md), choose **Internet relay**, enable
**Try a direct connection** and then choose **Start Internet peer mode**
on both devices. In Voice Lab enable **Allow test calls** separately before
starting if you want calls. Only try this with someone you trust with your
public and local IP addresses. Use a new `mmp1.` invite. The active route
can change during the conversation. The two Internet choices use the
same Internet ID.

For relay-only chat, leave the direct option off and follow these steps.

Both devices need Internet access. The **n0 public relay** can see your
IP address and chat ID, plus traffic timing and volume. Message content
is encrypted. Consider that exposure before starting. Selection alone
sends no relay requests. A local network failure never switches modes.

1. Stop any current endpoint, choose **Internet relay** on both devices,
   review the notice and choose **Start Internet relay**. No local IP
   selection is needed. The client sends the start type, the relay profile
   and a private directory to the core. Voice Lab adds `relay_voice` only
   after you explicitly enable test calls for this session.
2. Check that **Internet relay** and the relay hostname appear. Exchange
   the new relay invite privately and paste it on the other device. A local
   invite cannot be used in relay mode. Compare both full relay IDs over
   a separate trusted channel, even if you previously compared local IDs.
3. Consent, delivery and disconnect work as in a local chat. Disconnect
   returns to listening on the relay. Choose **Stop sharing** to leave the
   relay. If the relay cannot be reached or the connection is lost, the
   client stops sharing and returns to the local default. To try again,
   select and start the relay explicitly.

The offline checks simulate relay events. Both loopback tests make
connections only in direct mode. No Apple build check contacts a public relay.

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
