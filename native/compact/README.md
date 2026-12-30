# Manjaro Mobile in a single RAM image

This experimental build puts the Manjaro ARM root, Phosh, Squeekboard,
[Mobile Chat](../../iroh/chat/) and a local PIN screen inside the boot
payload. It needs no separate root transfer, SSH login or host credentials.
The root is read-only with a RAM overlay. **Power loss discards the PIN,
chat identity and all changes.** Each boot lets the person holding the
device choose a new PIN. This is a lab session, unsuitable for personal
data, persistent identity, emergency calls or unattended use.

<p>
  <img src="../../docs/screens/compact-start.png" width="27%" alt="Choose a temporary PIN on this boot">
  <img src="../../docs/screens/compact-sent-one.png" width="27%" alt="First virtual phone showing a delivered message and reply">
  <img src="../../docs/screens/compact-sent-two.png" width="27%" alt="Second virtual phone showing the reverse conversation">
</p>

These are real screenshots of two isolated virtual phones. The **virt**
build booted, unlocked and delivered messages in both directions. A separate
**akita** build fits the five Pixel 8a boot partitions and passed offline
package checks. Hardware boot of this revision remains unverified. The
[earlier physical result](../../docs/AKITA-HARDWARE.md) used a larger root
transferred over USB.

In the latest local Akita test with ten apps, Wi-Fi and the optional
desktop pack, the kernel and device tree matched the earlier handset
build byte for byte. The embedded RAM root and owner key changed.
The resulting `vendor_kernel_boot` image occupies 65,390,592 of
67,108,864 bytes. In QEMU the signed package reached the check that
stops the Pixel keypad on other boards. A real handset still has to
accept the images and start the desktop.

[Build in ten handset apps](apps/) with `--built-in-apps`. This adds
Files, Notes, Calculator, Settings, Contacts, Terminal, Clock, Sketch,
Gallery and an offline Guide. The [Mac link](apps/#pair-with-a-mac-without-an-app-pack)
can pair a compact virtual phone with the Swift app over loopback.
For a browser, desktop dialers and media players use the
[full apps preview](../apps/) or the desktop app pack.

The optional [desktop app pack](desk/) brings those apps to a compact
boot while keeping the on-screen PIN and chat. A trusted host supplies
the apps each time. A missing pack normally leaves the compact desktop
available. The virtual pair and offline Pixel package have been tested.
The USB app transfer still needs a physical 8a trial.

## Try two phones

On a QEMU host use Python 3.11+ and `qemu-system-aarch64` with virtio-gpu
and Cocoa or GTK support. The tested Mac used Apple Silicon and HVF. Put
the private **virt** build folder on the host with its permissions intact.
Only `boot/` and `SHA256SUMS` are needed. From the repository root run

```sh
bundle=/absolute/path/to/compact-virt
(cd "$bundle" && shasum -a 256 -c SHA256SUMS)
python3 -IB native/compact/preview.py "$bundle/boot" --pair
```

1. In each window choose a **new** 8–12 digit PIN and confirm it. Use
   the on-screen keys. Finish within three minutes, with less than one
   minute between taps. Cancel or timeout leaves the account locked.
   Close both windows and relaunch for another attempt.
2. On the lock screen drag up, then tap the same PIN and unlock.
3. Open **Mobile Chat** on each. In **Local network** tap **Start sharing**.
4. Tap **Exchange preview invites** on both within 30 seconds. Once the
   fields fill, tap **Connect** on just one. Compare both full IDs across
   the two screens before tapping **Accept** on the other.
5. Type a message. Wait for the keyboard to settle and tap **Send**.
   **Delivered** means the other core received it. Try a reply, then
   disconnect. Closing either phone discards both sessions.

The two guests have a private simulated Ethernet link over a Unix socket.
There is no host network adapter, Internet route, host clipboard transfer or
admin channel. The manual exchange uses a fixed one-hop unicast port on
this trusted link. It requires the right guest image, board, boot flags,
network interfaces, addresses and routes. It does not authenticate people.
It never dials or accepts. The hardware build omits this helper. The
ordinary [private invite flow](../../iroh/chat/#send-a-first-message-on-a-local-network)
still works. Internet relay requires Internet access, unavailable in this
preview. Omit `--pair` for a single offline phone. The `--headless` option
only runs the virtual machines. It cannot complete interactive enrollment.

## Check two screens automatically

Use the same private **virt** bundle after checking its hashes. On an
ARM64 host with hardware acceleration, install Tesseract with English
data in addition to QEMU. The check uses two 1,600 MiB guests. Close other
previews first. The tested host is Apple Silicon. Run one of these from the
repository root, matching the image to the test.

```sh
# Compact text image
python3 -IB native/compact/check_pair.py "$bundle/boot"

# Separate compact Call Preview image
calls_bundle=/absolute/path/to/compact-calls
(cd "$calls_bundle" && shasum -a 256 -c SHA256SUMS)
python3 -IB native/compact/check_pair.py "$calls_bundle/boot" --silent-calls
```

The check chooses one disposable PIN per guest, unlocks each screen,
exchanges preview invites, accepts the connection and types into both
windows. It checks the words, sides and delivery receipts on the two
screens. Call Preview also has to show **Test frames received** on both
phones and return to **Silent preview** after hangup.

This exercise accepts a connection automatically only inside its own
isolated virtual pair. It reads the guests' virtual displays through
private pipes and runs OCR locally. It never controls a host window or
connected phone. It writes no screenshots or message transcripts.
Press Ctrl+C to stop. A changed layout, different font or slow guest can
cause a timeout. Use the [interactive pair](#try-two-phones) to inspect it.

## Silent call preview

The optional **Call Preview** runs the same chat GUI and Iroh call
protocol on a private pair of virtual phones. It generates and checks a
known pattern of samples on each side. It never opens an audio device.
Use this profile only with `--pair`. It rejects a single offline phone,
physical hardware, relay mode and any other network layout.

Use the [build instructions](#build-from-a-trusted-apps-stage) below with
the Linux executable from the [voice build](../../iroh/chat/build/#optional-voice-builds)
and its own trusted hash. Use a new folder for this version.

```sh
"$repo/native/compact/assemble.sh" virt "$src" "$kernel" "$PWD/compact-calls" --silent-calls
python3 -IB "$repo/native/compact/verify.py" "$PWD/compact-calls/boot" \
  --mode virt --silent-calls --ramdisk-only --enroll-build "$PWD/compact-calls/build" \
  --chat-sha256 "$AKITA_CHAT_SHA256"
```

Transfer `boot/` and `SHA256SUMS` privately and [launch both phones](#try-two-phones).
Open the chat icon on each. **Silent preview** appears on the first screen.
Tap **Start sharing**, exchange invites, connect and compare both IDs as above.

1. Tap **Call** on one phone. On the other, tap **Answer** within 25 seconds.
   Check for **Test frames received** on both. A connected chat by itself
   cannot produce that label.
2. Type a message and wait for **Delivered**. Reply while the call is open.
3. Tap **Mute**. After five seconds the other phone should show
   **No incoming audio**. Tap **Unmute** and watch that notice clear.
4. Tap **End call**. Try a return call and **Decline**. Both messages stay
   visible until the chat ends. Closing either virtual phone clears both.

The image verifier compares the special launcher and both test files to
the checkout. It also checks for the voice feature markers. Verify the
helper digest independently. These checks cannot establish hardware audio.

## Build from a trusted apps stage

Use an unprivileged account in a dedicated disposable Debian ARM64 VM.
Follow the [builder setup](../README.md#build-once-in-an-arm64-linux-vm),
the [display variant](../../kernel/#explicit-display-lab-variant) and the
[early thermal build](../../kernel/EARLY-THERMAL.md). Pass that last
build directory as `kernel` below. The pinned release is
`7.3.0-rc6-akita-lab2-03014b76-display330-tmu`. Use the same kernel for
the apps stage and the compact output. A baseline kernel lacks the display
profile. Install the additional build dependencies in the builder.

```sh
sudo apt-get install libgtk-3-dev libglib2.0-bin pkg-config
```

Follow the [apps build](../apps/#build-a-bundle) with `--stage apps`
and `AKITA_DESKTOP=apps`. Skip sample media if desired. Keep its clean
root and matching installed modules in `private/stage/root`. The source
tree must be quiescent and trusted. Never point this at a personal root.
Use the [Linux ARM64 chat release](../../iroh/chat/build/) with its
independently recorded digest. Set `repo` to the checkout's absolute
path. Use fresh output paths without whitespace.

```sh
umask 077
kernel="$PWD/akita-early-thermal"
src="$PWD/private/stage/root"
export AKITA_CHAT_BINARY="$PWD/linux/mm-chat"
export AKITA_CHAT_SHA256="$CHAT_SHA256"
unset AKITA_SAMPLE_DIR
"$repo/native/compact/assemble.sh" virt "$src" "$kernel" "$PWD/compact-virt"
python3 -IB "$repo/native/compact/verify.py" "$PWD/compact-virt/boot" \
  --mode virt --ramdisk-only --enroll-build "$PWD/compact-virt/build" \
  --chat-sha256 "$AKITA_CHAT_SHA256"
```

The builder compiles the keypad and credential supervisor, runs their
checks, and uses sudo for private staging and SquashFS. It rebuilds GTK
schemas and checks selected executables against the Manjaro ARM loader.
The pinned [file list](seat4.list) comes from the matching package layout.
The [selector](select_root.py) drops old login and voice components, locks
accounts and enforces the masks. The list pins paths. It cannot authenticate
a package mirror or a hostile input tree. The generated initramfs uses
legacy LZ4 with a 66,900,000-byte ceiling. The embedded root hash detects
a transfer or packaging mismatch. It does not establish a trusted signer.

The keypad runs without root on a dedicated compositor. A separate
supervisor receives a single confirmation over an anonymous local socket,
checks the sender and client exit, and writes the PIN through a private
pipe. A failed setup never starts a usable desktop. Phosh explicitly
starts with `--locked`. The startup check verifies the foreground session
and the running command line. On Phosh 0.37, login1's initial lock hint
can be false even while the lock screen is visible.

## Check a Pixel 8a candidate offline

To include on-device wireless controls, follow the [optional Wi-Fi
build](wlan/). It requires private firmware and has separate checks.

Use `akita` for the touch-only Pixel profile. Omit `--usb-network` on both
commands for an offline candidate. With it, the optional NCM gadget offers
`169.254.42.1/16` without a gateway. If the connected Mac has a different
link-local address on the same interface, select those addresses in the
two Local network forms. Use a private invite and verify both IDs. This
compact NCM path still needs a test on hardware.

Use the [pinned AOSP tools](../../boot/) and point `tools` at their
`system` directory. The commands below never connect to a phone.

```sh
out="$PWD/compact-akita"
"$repo/native/compact/assemble.sh" akita "$src" "$kernel" "$out" --usb-network
python3 -IB "$repo/boot/build.py" --kernel "$out/boot/Image" \
  --initramfs "$out/boot/initramfs.cpio.lz4" --dtb "$out/boot/zuma-akita.dtb" \
  --mkbootimg "$tools/tools/mkbootimg/mkbootimg.py" \
  --mkdtboimg "$tools/libufdt/utils/src/mkdtboimg.py" --out "$out/unsigned"
python3 -IB "$repo/native/compact/verify.py" "$out/boot" "$out/unsigned" \
  --unpack-bootimg "$tools/tools/mkbootimg/unpack_bootimg.py" \
  --mode akita --usb-network --enroll-build "$out/build" \
  --chat-sha256 "$AKITA_CHAT_SHA256"
```

The verifier uses `unsquashfs`, `lz4` and device-tree tools. It unpacks the
actual boot components and checks the expected board inputs, root digest,
inventory, account locks, startup programs and service links. Bootloader
acceptance, power management, thermal safety and radio operation cannot be
inferred from this check. Keep every generated package private. This
directory contains no installer. Do not pass these images to the existing
USB root loader, use them as recovery media, or relock a device with them.

### Check the locally signed package on a virtual board

The Wi-Fi and USB variant passed [offline owner signing](../../boot/owner/)
with a fresh development key and the matching Pixel 8a factory archive.
The stock Google verification metadata does not match this key. Neither
signing nor the following test changes a bootloader or contacts a phone.

After the compact audit above and local signing, use the same private
directory containing `boot/`, `unsigned/` and `owner/`. Use Python 3.11+,
the owner tools and QEMU. Supply absolute paths. Here `tools` still names
the `system` subdirectory used for the unsigned build.

```sh
python3 -IB native/compact/check_handoff.py "$out" \
  --factory "$FACTORY" --tools "$(cd "$tools/.." && pwd -P)"
```

The check repeats the local signature and hash checks, extracts the
packaged kernel and ramdisks, checks them against the board files and
boots them on a diskless QEMU `virt` machine without a network adapter.
QEMU supplies the virtual device tree. The Pixel overlay is checked
offline. The guest verified its embedded root, switched to Manjaro and
reached systemd 255. The expected final marker is `STOP GUARDS` because
the Pixel profile must refuse to start a keypad on the wrong board.
This verifies early boot and board separation. It leaves physical
bootloader acceptance, Pixel display and touch testing outstanding.

To include the matching full OTA and test how the host detects a damaged
copy of each image, [rehearse the whole package offline](../../recovery/#rehearse-a-compact-package-offline).
