# Optional desktop apps for a compact boot

The Pixel 8a has a 64 MiB `vendor_kernel_boot` partition. The Manjaro
desktop used in the [full preview](../../apps/) has a 922 MB compressed
root. This build keeps the bootable compact system, PIN screen, keyboard
and Iroh chat on the phone side. It can load the other apps from a
trusted host into RAM at startup. There is no SSH login or host password.

To keep [ten built-in tools](../apps/) available even if the upload is
skipped, add `--built-in-apps` just before `--app-pack` in both the
compact build and verification commands. For a Mac link with a smaller
image and no app transfer, see [compact pairing](../apps/#pair-with-a-mac-without-an-app-pack).

**The app pack works in QEMU.** The signed, private Pixel 8a candidate
passed offline verification and refused to start a session on the wrong
board. This revision still needs a hardware test. The [earlier physical
boot](../../../docs/AKITA-HARDWARE.md) used another image and a streamed
root. Do not use its transfer or slot scripts here.

<p>
  <img src="../../../docs/screens/desk-home.png" width="23%" alt="Manjaro Mobile app grid after receiving the desktop pack">
  <img src="../../../docs/screens/desk-notes.png" width="23%" alt="Editing a temporary trail note in Notes">
  <img src="../../../docs/screens/desk-video.png" width="23%" alt="Clapper playing the sample animation">
  <img src="../../../docs/screens/desk-call.png" width="23%" alt="A delivered message and a reply during the silent call preview">
</p>

These are screenshots from virtual phones during app pack testing.
The fourth shows the optional `--silent-calls` build.

## Run two phones

Use a trusted build on a private Mac or Linux host. Each phone needs
4 GiB of RAM. Install Python 3.11+ and QEMU with virtio-gpu, virtio sound,
user networking and Cocoa or GTK. On the host, keep `boot/` and
`SHA256SUMS` from the **virt** build in a private directory. Keep the
matching `apps.sqfs` at mode 0600, owned by you, with no links. Compare
the boot manifest and pack digest with the records from your builder.
In a checkout of the same revision run

```sh
bundle=/absolute/path/to/private/desk-virt
pack=/absolute/path/to/private/desktop/apps.sqfs
sha=REPLACE_WITH_THE_TRUSTED_APP_PACK_SHA256
(cd "$bundle" && shasum -a 256 -c SHA256SUMS)
python3 -IB native/compact/desk/upload.py --preview "$bundle/boot" --pair "$pack" "$sha"
```

Omit `--pair` for one window. Add `--headless` to verify the transfer
and mount receipts and close automatically before interactive setup.
A receipt confirms the mount. It cannot confirm that the desktop launched.

1. Choose and confirm a new 8–12 digit PIN on each keypad. Finish within
   three minutes. Swipe up, enter the PIN for that window and unlock.
2. Tap the chat icon. Choose **Local network → Start sharing** on each.
   Tap **Exchange preview invites** on both within 30 seconds.
3. Tap **Connect** on one. Check that both complete IDs match across
   screens. **Accept** on the other, send a message and reply. **Delivered**
   means the peer application acknowledged the text.
4. On a silent-call build, tap **Call** and then **Answer** on the other
   screen within 25 seconds. Both should show **Test frames received**.
   No microphone or speakers are connected.
5. Use **Files** to browse sample media, **Console** for a shell and **Web**
   for the local guide. The six-second movie ends on a black screen.
   To replay, reopen `Videos/Morning-Tide.webm` in Clapper.
   Close either window to end the pair. Both sessions, messages, PINs,
   keys and files disappear.

The preview has a private Ethernet segment with a restricted QEMU
user-mode network. Only the app upload ports bind on host loopback.
There is no Internet route, physical USB passthrough, host disk, SIM,
GPS, camera or microphone. Avoid personal data and untrusted web content.

## Mac and one virtual phone

Use a trusted Apple silicon Mac with Xcode and Swift 6, macOS 14 or
later and enough free memory for one 4 GiB phone. Follow the
[Apple build](../../../iroh/chat/apple/) to prepare the standard Mac
chat app and [static library](../../../iroh/chat/build/). Use the
text-only `virt` bundle, pack and trusted digest from the preceding
section. Run these commands in the checkout root, after checking the
bundle manifest.

```sh
tools="$HOME/mm-preview-tools"
native/compact/desk/build-mac.sh "$HOME/mm-chat-apple/mac/libmm_chat.a" "$tools"
python3 -IB native/compact/desk/mac_preview.py \
  "$bundle/boot" "$pack" "$sha" "$tools/read-invite"
```

1. Choose and confirm a temporary PIN on the virtual keypad. Swipe up
   and unlock. Open **Mobile Chat → Local network → Start sharing → Show QR**.
   Leave the entire code visible. **Exchange preview invites** is for two
   virtual phones.
2. Open the standard Mac chat app, select **Local → Loopback · 127.0.0.1**
   and **Start sharing**. Return to the launcher's foreground Terminal.
3. Press Return once. The launcher reads one frame from its virtual
   phone through a private pipe. The Mac app's QR decoder checks the
   code. If the code is unreadable, show it and press Return again.
4. Paste the **Terminal invite** into the Mac app. It keeps the phone's
   identity and token and replaces its virtual address with a temporary
   loopback destination. The original QR address only works inside QEMU.
5. Connect on the Mac. Compare both full IDs, accept on the phone and
   try a message each way. Leave the launcher running during chat.
   Return in Terminal closes the link and discards the phone.

<img src="../../../docs/screens/desk-mac.png" width="255" alt="Manjaro showing a message from the Swift test client and the delivered reply">

This preview needs no SSH login, network adapter changes, desktop
recording, camera or microphone. The upload uses a restricted QEMU network.
The chat link uses an unnamed socket pair and one loopback UDP port,
pinned to the first eligible local sender. A different local program
can claim that port first. Use a private machine, keep invites out of
logs and remember that clipboard managers can save them. If sharing
stops or the link fails, close the preview and start fresh.

### Check the Mac link automatically

The check starts its own headless phone and a disposable
[Swift fixture](../../../iroh/chat/tests/art/). Only the virtual phone
receives taps and keys. No Terminal invite is printed or copied. The
test enters a random PIN, opens the GTK app, reads its QR over a pipe,
declines the first request and accepts the next. It checks a Khmer
message receipt, the typed reply and a clean disconnect.

```sh
python3 -IB native/compact/desk/check_mac.py "$bundle/boot" "$pack" "$sha" "$tools"
```

For calls use a new tools directory, a voice-enabled Mac library and a
matching **`--silent-calls`** virtual build. Use the same app pack.
Verify that bundle's manifest separately. Run the following with
`VOICE_LIBS` and `voice_bundle` pointing at the appropriate private builds.

```sh
voice_tools="$HOME/mm-preview-voice-tools"
native/compact/desk/build-mac.sh "$VOICE_LIBS/mac/libmm_chat.a" "$voice_tools" --silent-calls
python3 -IB native/compact/desk/check_mac.py \
  "$voice_bundle/boot" "$pack" "$sha" "$voice_tools" --silent-calls
```

The Swift peer sends a fixed test pattern and checks the phone's
synthetic frames, session, call number and sequence. It verifies that
the phone's transmission stops during mute, resumes after unmuting
and works on a return call. This exercises the Swift bridge, Rust core
and GTK UI. No SwiftUI window or live sound is involved. Use the
matching portrait layout on an idle Mac. The check times out after three
minutes. The interactive Mac preview above is for text only.

## Build the matching pair

Start in a disposable **ARM64 Linux** builder with the [compact build
prerequisites](../#build-from-a-trusted-apps-stage). Use a trusted,
quiescent `--stage apps` root, the matching display kernel and the pinned
ARM64 Linux chat helper. Use SquashFS tools with `-tar` input support.
Set `repo`, `src`, `kernel`, `AKITA_CHAT_BINARY` and `AKITA_CHAT_SHA256` as
in the compact instructions. Use a new output directory for each build.
Do not run the selector against an installed system or personal home.

```sh
umask 077
unset AKITA_SAMPLE_DIR
desktop="$PWD/desktop"
"$repo/native/compact/desk/build.sh" "$src" "$desktop"
pack="$desktop/apps.sqfs"
sha=$(cut -d' ' -f1 "$desktop/apps.sha256")
python3 -IB "$repo/native/compact/desk/verify_pack.py" "$pack" "$sha"
out="$PWD/desk-virt"
"$repo/native/compact/assemble.sh" virt "$src" "$kernel" "$out" --app-pack "$pack" "$sha"
python3 -IB "$repo/native/compact/verify.py" "$out/boot" --ramdisk-only \
  --mode virt --app-pack "$pack" "$sha" --enroll-build "$out/build" \
  --chat-sha256 "$AKITA_CHAT_SHA256"
```

- For sample media, prepare the [standard fixtures](../../apps/samples/)
  when building the apps stage. Append `--samples` to the `build.sh`
  command. Only the three files with the expected hashes are accepted.
  Custom recordings and extra home files are excluded.
- For silent calls select the [voice-enabled ARM helper](../../../iroh/chat/build/#optional-voice-builds)
  and add `--silent-calls` immediately before `--app-pack` in both
  `assemble.sh` and `verify.py` commands. This option is virtual only.
- Record the trusted digests separately. A checksum generated alongside
  a file cannot establish where the file came from. The build checks
  ownership, paths, inventory, app components and sample hashes. It
  cannot establish the trustworthiness of third-party package contents.
  Do not distribute these generated images, the pack or private keys.

## Check a Pixel 8a candidate offline

Use the same `pack` and `sha`. The `akita` profile requires `--usb-network`
for delivery. To add the [optional Wi-Fi panel](../wlan/), include
`--wifi-lan "$wifi" "$regdb"` before `--app-pack` on both commands.
Point `tools` at the pinned AOSP `system` directory as in the
[compact package instructions](../#check-a-pixel-8a-candidate-offline).

```sh
out="$PWD/desk-akita"
"$repo/native/compact/assemble.sh" akita "$src" "$kernel" "$out" \
  --usb-network --app-pack "$pack" "$sha"
python3 -IB "$repo/boot/build.py" --kernel "$out/boot/Image" \
  --initramfs "$out/boot/initramfs.cpio.lz4" --dtb "$out/boot/zuma-akita.dtb" \
  --mkbootimg "$tools/tools/mkbootimg/mkbootimg.py" \
  --mkdtboimg "$tools/libufdt/utils/src/mkdtboimg.py" --out "$out/unsigned"
python3 -IB "$repo/native/compact/verify.py" "$out/boot" "$out/unsigned" \
  --unpack-bootimg "$tools/tools/mkbootimg/unpack_bootimg.py" \
  --mode akita --usb-network --app-pack "$pack" "$sha" \
  --enroll-build "$out/build" --chat-sha256 "$AKITA_CHAT_SHA256"
```

Follow the [offline signing check](../#check-the-locally-signed-package-on-a-virtual-board)
separately. Local development signatures differ from Google's verification
metadata. This is a lab build with no installer or guarantee of bootloader
acceptance. Preserve a working recovery path.

### USB delivery

Only for a matching lab image already starting on a Pixel 8a. On the Mac,
start the uploader while waiting for the Linux USB interface to appear.

```sh
python3 -IB native/compact/desk/upload.py --usb "$pack" "$sha"
```

This command cannot install an image, reboot a phone or choose a slot.
It requires a unique matching NCM adapter and a private link-local route.
An optional `--interface enN` narrows the choice. It does not override
the checks. The host waits up to 60 seconds for the interface and binds
to it explicitly. Linux waits up to 18 seconds for setup and then up to
40 seconds for an offer on `usb0` at `169.254.42.1:24829`. The transfer
must finish within 165 seconds. The virtual offer window is 18 seconds.
Do not put a switch, untrusted adapter or another user on this link.

## Boot behavior and boundaries

- The compact root pins the exact pack length and SHA-256. The link
  checks restrict where a connection can come from. The upload protocol
  provides **no confidentiality or sender authentication**. Use a
  physical cable you control or the isolated virtual network. No chat
  traffic, messages, PINs or user files are part of the upload.
- Before login, an unprivileged helper reads one bounded stream into
  RAM. The parent checks the length and digest independently, checks
  the link again and mounts the verified SquashFS read-only. A second
  read-only overlay extends `/usr`, with the embedded system first.
  The original `/etc` policy, login path and storage restrictions remain.
  Only then does the receiver send a mount receipt.
- Missing, incomplete or mismatched data normally leaves the compact
  session available. If the final receipt is lost, check the screen.
  A failed cleanup or service timeout blocks login. No partial app
  pack is accepted. The listener does not reopen after setup.
- Both virtual phones exchanged messages and delivery receipts. The
  silent pair accepted, muted, resumed, declined and returned calls.
  Files, Console, Settings, Web, Calculator, Notes and media opened.
  Music indexed the generated track and playback advanced on a silent
  sink. Contacts, Chats and Maps opened without an account or public
  tile server. Camera reported no device. The SIP dialer opened and
  GNOME Calls had no configured line.
- Tests with no sender and an interrupted transfer reached the keypad.
  In separate disposable fault-injection builds, a failure writing the
  samples removed the partial files and detached the overlay. A forced
  unmount failure blocked the keypad and produced no receipt.
- The sample pack contained 12,554 selected app files and was
  250,257,408 bytes compressed. Rebuilding from the same stage produced
  identical bytes. With private Wi-Fi inputs and USB, the tested Akita
  initramfs was 65,287,353 bytes and `vendor_kernel_boot.img` was
  65,343,488 bytes. All five images fit the offline limits. The virtual
  boot check stopped at the wrong-board guard as expected.

**No verified physical USB app transfer, Wi-Fi association, cellular data,
live Pixel audio, camera capture, carrier calls or emergency service.**
Keep a working phone and independent emergency communications.
