# Ten built-in apps for Manjaro Mobile

A phone built with `--built-in-apps` can open these apps as soon as you
unlock Phosh. They use the GTK 3 and Python runtime already in the
[compact image](../). Each app runs as the regular handset user. No
desktop pack, laptop, account or network is needed to use the tools.

**The session lives in RAM. Restarting or losing power clears your
files, contacts, PIN and Iroh identity.** Use test data. This build
has no verified carrier or emergency calling.

<p>
  <img src="../../../docs/screens/tools-home.png" width="23%" alt="Phosh grid with Chat, Files, Notes and Guide at the top">
  <img src="../../../docs/screens/tools-notes.png" width="23%" alt="Writing a checklist with the on-screen keyboard">
  <img src="../../../docs/screens/tools-sketch.png" width="23%" alt="Freehand strokes on the touch canvas">
  <img src="../../../docs/screens/tools-gallery.png" width="23%" alt="The built-in Jade Summit illustration in Gallery">
</p>

These are real QEMU screenshots. With the compact app set, the four
favorites are Mobile Chat, Files, Notes and Guide. The Wi-Fi build
places Wi-Fi second. A silent call build changes the chat launcher.

## Things to try

| App | Try this |
| --- | --- |
| Notes | Tap **New note**, enter a title, write a list below it and tap **Save**. Changing a saved title saves a separate copy. |
| Files | Open **Documents**, choose the note, then tap **Open note**. Try copying it under a new name. This browser lists the regular files in five session folders. |
| Sketch | Draw a few strokes. Choose a color or change the width. Tap **Save → Save PNG** and keep the suggested name. |
| Gallery | Open your sketch from **Pictures**. Try **Next** and **Zoom**. The Jade Summit sample comes from the original desktop illustration. |
| Calculator | Tap **20 + 15 % =** for a total of 23. The calculator uses decimal arithmetic and evaluates chained operations from left to right. |
| Contacts | Save a name with an optional number or 64-character Iroh ID. Copying the ID does not pair a device. You still need a current invite. |
| Clock | Try the stopwatch and a ten-second timer. Keep it open. The timer ends silently and the displayed UTC time may be inaccurate. |
| Settings | Turn on **Show seconds** and check the system clock. Scroll for RAM, uptime and kernel details. |
| Terminal | Run `uname -m`, `id -un` and `pwd`. This is a local Bash session with visible line input and bounded scrollback. Avoid passwords and full-screen programs. |
| Guide | Read the pairing steps and the limits of the installed build while offline. |

<p>
  <img src="../../../docs/screens/tools-settings.png" width="26%" alt="Show seconds enabled in Settings and in the Phosh clock">
  <img src="../../../docs/screens/tools-terminal.png" width="26%" alt="The local shell reports aarch64, handset and its home directory">
  <img src="../../../docs/screens/tools-both.png" width="26%" alt="Desktop apps and the compact applications in one Phosh grid">
</p>

Notes uses UTF-8 text up to 64 KiB. Gallery reads PNG and JPEG files
up to 8 MiB, 16 megapixels and 8,192 pixels along either axis. The
built-in file browser can copy and delete files up to 8 MiB, with
confirmation before deletion. These apps use the same session home.
They reject links and check for conflicting saves between editors.
They are not a sandbox for material from untrusted peers.

## Build and run

Prepare the [private ARM64 stage](../#build-from-a-trusted-apps-stage),
kernel, chat executable and trusted SHA-256 as in the compact recipe.
Use a new absolute output path.

```sh
out="$PWD/compact-tools"
"$repo/native/compact/assemble.sh" virt "$src" "$kernel" "$out" --built-in-apps
python3 -IB "$repo/native/compact/verify.py" "$out/boot" --ramdisk-only \
  --mode virt --built-in-apps --enroll-build "$out/build" --chat-sha256 "$AKITA_CHAT_SHA256"
```

On a trusted QEMU host, keep `boot/` and `SHA256SUMS` together. Verify
the manifest against the private builder's record. From this checkout run

```sh
bundle=/absolute/path/to/private/compact-tools
(cd "$bundle" && shasum -a 256 -c SHA256SUMS)
python3 -IB native/compact/preview.py "$bundle/boot" --pair
```

Omit `--pair` for one offline window. Each window needs 1,600 MiB of
guest RAM. Choose and confirm a fresh 8–12 digit PIN on the keypad.
Swipe up on the lock screen, then enter the same PIN for that window.
For [chat between the two phones](../#try-two-phones), choose **Local
network**, then **Start sharing** on each. Exchange the preview invites
and compare both full IDs before accepting.

For a [silent test call](../#silent-call-preview), use the voice-enabled
helper and add `--silent-calls` **before** `--built-in-apps` in both
build and verification. For the optional [full desktop](../desk/), put
`--built-in-apps` after the network or call options and immediately before
`--app-pack`. A combined build labels overlapping apps **Pocket Files**,
**Quick Notes**, **Quick Calc**, **Address Book**, **Timer** and
**Quick Settings**. These labels stay the same if the transfer is skipped.
The GNOME apps have their own settings and address book.

## Pair with a Mac without an app pack

Build the [Mac QR tools and matching client](../desk/#mac-and-one-virtual-phone).
Use a compact **virt** bundle, not a bundle that waits for a desktop pack.
From the checkout in a private foreground Terminal run

```sh
python3 -IB native/compact/desk/mac_preview.py --compact "$bundle/boot" "$tools/read-invite"
```

Open Mobile Chat on the Mac and pick **Local → Loopback → Start sharing**.
On the virtual phone choose **Local network → Start sharing → Show QR**.
Press Return in Terminal to read that virtual screen once. Paste the
temporary Terminal invite into the Mac app. Compare the full IDs, accept
on the phone and try a reply. Keep the invite private. Press Return again
in Terminal to discard the phone.

The compact link uses an inherited datagram socket and local loopback.
There is no pack uploader, host microphone or camera. To run the
automated Apple silicon test with disposable endpoints use

```sh
python3 -IB native/compact/desk/check_mac.py --compact "$bundle/boot" "$tools"
```

For the silent-call version supply the matching voice tools and voice
preview bundle and add `--silent-calls` to the check.

## Test results and limits

The text and silent-call virtual builds passed the Mac QR, decline,
accept, Khmer delivery and reply tests. The call test also verified
two synthetic calls with mute and resume. All ten apps opened under
Phosh. Tests included saving and reopening a note from Files, copying
and deleting the copy, saving a drawing and viewing it in Gallery,
changing the clock display and running a shell as `handset`.
Another QEMU build opened the tools alongside the full desktop and
again with the app pack absent.

In the private 8a build with Wi-Fi, USB networking and the optional
pack receiver, the compressed ramdisk measured 65,318,258 bytes. The
corresponding `vendor_kernel_boot.img` was 65,374,208 bytes. The five
images passed local package and owner checks, and the virtual board
was rejected before login as expected. **This version has not been
booted on a physical phone.** The earlier [hardware tests](../../../docs/AKITA-HARDWARE.md)
used a streamed root. Keep images, signing keys and firmware private.
