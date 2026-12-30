# Manjaro Mobile app preview

Run one Manjaro ARM phone, connect two over a private virtual LAN, or
chat between the Mac and a virtual phone. The [Pixel 8a hardware
trial](../../docs/AKITA-HARDWARE.md) used an earlier, smaller desktop.
The expanded image has passed in QEMU only.

For the same apps with an on-screen PIN, try the [compact desktop
pack](../compact/desk/). It uses the clean stage from the build below
and loads the extra apps into RAM before login. The Pixel 8a version
requires a matching USB host to load the pack on each boot.

<p>
  <img src="../../docs/screens/mobile-home.png" width="23%" alt="Phosh app grid with Mobile Chat, Web, Files and Settings pinned">
  <img src="../../docs/screens/mobile-local.png" width="23%" alt="Mobile Chat ready to share on the private network">
  <img src="../../docs/screens/mobile-chat.png" width="23%" alt="First virtual phone with delivered English and Khmer messages">
  <img src="../../docs/screens/mobile-reply.png" width="23%" alt="The same conversation on the second phone">
</p>

Each guest uses a volatile root. Powering off discards files, identities,
PINs, settings and contacts. No guest gets a SIM, camera, microphone, USB
passthrough, host drive or Internet route. Audio goes to a silent virtual
device. **This is a lab. It cannot place emergency calls.**

## Try the desktop

First [build a private bundle](#build-a-bundle) or use one you already own.
Follow the [QEMU host requirements](../README.md#run-on-the-mac-or-another-qemu-host).
Allow 4 GiB per guest. Use a trusted checkout, terminal and host. Run only
one preview at a time. From the repository root, choose one command.

```sh
lab=/absolute/path/to/private/lab

# One phone
python3 native/apps/preview.py "$lab"

# Two phones with a private virtual LAN and optional invite transfer
python3 native/apps/preview.py "$lab" --pair --copy-invite

# A single phone with a private link to the Mac chat client
python3 native/apps/preview.py "$lab" --host-chat

# No windows or user input. Check Phosh, chat, receipts and shutdown.
python3 native/apps/preview.py "$lab" --pair --headless --check-chat
```

1. In an interactive preview, choose a **new 8 to 12 digit PIN** at the
   terminal for each phone. The prompt hides input. Keep the terminal open.
2. Drag up on the lock screen, enter the temporary PIN and tap the handset
   button. Mobile Chat is the green speech bubble at the top left of a
   chat-enabled build. **Chats** is a separate app.
3. Close a QEMU window or press Control-C in the terminal to discard the
   preview. A forgotten PIN disappears with the guest.

### Two phones

On both phones open **Mobile Chat**, leave **Local network** selected
and tap **Start sharing**. The first address should be `10.77.0.1` and the
second `10.77.0.2`. The control address `10.0.2.15` belongs to both guests
on separate networks and cannot reach the other phone.

With `--copy-invite`, leave **Friend’s invite** empty on phone two and
press Return at the terminal prompt. The launcher fills that field over
the authenticated guest control connections, without using the host
clipboard. It does not click any buttons or store the invite. Type `s`
and press Return to skip. Without this option enter phone one’s invite
manually on phone two.

On phone two tap **Connect**. Check that both full IDs agree across
the two screens, then choose **Accept** on phone one. Send a message
and reply. **Delivered** means the other endpoint acknowledged receipt.
Disconnecting clears the conversation. Use **Stop** to retire the invite.

### Silent calls on two desktops

Keep all the desktop apps and add **Call Preview** for this boot. Use an
absolute path to the [voice-enabled static ARM64 helper](../../iroh/chat/build/#optional-voice-builds)
and its SHA-256 from a trusted build. Choose one command.

```sh
# Interactive
python3 -IB native/apps/preview.py "$lab" --pair --silent-calls "$VOICE_HELPER" "$VOICE_SHA256"

# Automatic checks and clean power-off
python3 -IB native/apps/preview.py "$lab" --pair --headless --silent-calls "$VOICE_HELPER" "$VOICE_SHA256"
```

1. Choose two temporary PINs at the terminal and unlock both phones.
2. Open **Call Preview** on each. Look for **Silent preview**.
3. Tap **Start sharing** on each and then **Exchange preview invites**
   on both within 30 seconds. Tap **Connect** on just one phone.
4. Compare both full IDs across the screens and choose **Accept** on the
   other phone. Chat and call consent are separate.
5. Tap **Call** and then **Answer** on the other phone within 25 seconds.
   Both should report **Test frames received**. Send a message during the
   call. Try **Mute** for at least five seconds, **Unmute** and **End call**.

The temporary launcher has its own local identity and uses generated audio
with no microphone or speaker. It checks the private pair and refuses other
network layouts. Its files disappear with the guest. The source image and
regular Mobile Chat launcher stay unchanged. Use this option separately
from `--copy-invite`, `--host-chat` and `--check-chat`.

The automated check starts both desktops and runs their helpers as
`handset`. It checks explicit acceptance, decline, test audio in both
directions, mute, recovery, message receipts, role reversal and clean
shutdown. The interactive steps above also test the GTK controls.

### Mac and one phone

For a compact boot with a PIN keypad and a separate app pack, use the
[QR-based Mac preview](../compact/desk/#mac-and-one-virtual-phone). The
instructions below apply to the full desktop image with SSH.

Run the [Mac app](../../iroh/chat/apple/) alongside the `--host-chat`
preview. Use a private terminal. Anyone who can see its contents can
copy the invitation. Other apps can retain clipboard contents.

1. On the phone choose **Local network** and **Start sharing**. On the
   Mac choose **Local**, select **Loopback · 127.0.0.1** and start sharing.
2. Press Return at the launcher prompt to display a temporary invite.
   Paste that **terminal invite** into the Mac app. It carries the phone’s
   ID and invitation token with a local destination the Mac can reach.
3. Select **Connect** on the Mac, check the two full IDs, accept on the
   phone, then exchange messages. Leave the terminal on the invite screen
   until finished. Press Return again to close the link.

The launcher verifies the active GTK window and the matching handset
process and socket. It carries Iroh datagrams over the existing pinned
SSH connection to that one socket. The Mac listener binds only to
`127.0.0.1` and takes one local sender. The phone gets no new route.
Closing the guest, stopping sharing or ending the link closes the path.
This mode measures application interoperability. It cannot measure Wi-Fi
quality or demonstrate a radio connection.

For [real devices](../../iroh/chat/) on a private LAN, exchange one
ordinary invite directly. For different networks, both people can opt
into **Internet relay** after reading the notice. The isolated preview
cannot reach that service.

## Apps and checks

The expanded build contained 621 packages. The profile checks for 21
desktop launchers in addition to Akita Calls and optional Mobile Chat.
The table combines tests from the app bring-up and the final preview.

| Apps | What was observed in a virtual phone |
| --- | --- |
| Web, Files, Console | Web rendered the local guide. Files opened folders and images with one tap. Console accepted shell input. |
| Settings, Mobile Settings | Settings opened Appearance without an active network manager. |
| Calculator, Notes, Text Editor | Calculation, note editing and a file save worked in RAM. |
| Mobile Chat, Chats, Contacts | Iroh delivered messages and replies. Chatty opened without an account. A synthetic local contact was created. |
| Maps | Pan and zoom UI with no location fix or downloaded map. Only synthetic tiles were tested. |
| Calls, Akita Calls | GNOME Calls reported no configured line. The [SIP dialer](../../dialer/) and [Iroh voice tests](../../iroh/) have separate setup requirements. |
| Camera, Image Viewer | Camera reported no capture device. Image Viewer opened and zoomed the sample picture. |
| Music, Clapper | The library indexed the sound check. Playback advanced on the virtual audio sink and the video showed moving frames. |

The preview uses Phosh and Phoc at 1080 × 2400 with a scale of 3. The
virtual display omits the oversized default EDID so the on-screen keyboard
can use its full height. Web and Notes use software compositing. Web opens
an [offline guide](start/index.html). The signed ARM package snapshot
included Epiphany 45.2 and WebKitGTK 2.42.5. Keep it on a trusted test
network and avoid untrusted sites, accounts and sensitive information.

## Build a bundle

Start with the [ARM64 Linux builder](../README.md#build-once-in-an-arm64-linux-vm).
Follow it through the kernel build, then use the commands below instead
of its final rootfs and assembly steps. The `apps` package stage adds the
desktop packages. `AKITA_DESKTOP=apps` then sets up the launchers and local
guide in a fresh stage. It leaves network managers masked on the RAM image.

For chat, [build the Linux ARM64 executable](../../iroh/chat/build/) and
privately transfer `linux/mm-chat` to the builder with executable mode 0700.
Set `CHAT_SHA256` to its independently recorded digest. For media, follow
the [sample prerequisites](samples/) and generate the three fixtures.
Both additions are optional. Omit both chat variables to skip Mobile Chat.
Omit the sample generation and `AKITA_SAMPLE_DIR` to skip the fixtures.

```sh
umask 077
sudo "$repo/rootfs/rebuild-manjaro-arm-rootfs.sh" "$PWD/manjaro" --stage apps --mirror mirrorservice

python3 -B "$repo/native/apps/samples/generate.py" "$PWD/samples"
python3 -B "$repo/native/apps/samples/generate.py" --check "$PWD/samples"

export AKITA_DESKTOP=apps
export AKITA_CHAT_BINARY="$PWD/linux/mm-chat"
export AKITA_CHAT_SHA256="${CHAT_SHA256:?Set the verified Linux executable digest}"
export AKITA_SAMPLE_DIR="$PWD/samples"
JOBS=3 "$repo/native/assemble-lab.sh" "$PWD/manjaro" "$PWD/kernel" "$PWD/private"
(cd private/lab && sha256sum -c SHA256SUMS)
```

Keep the output directory private. Transfer only `private/lab` to the
QEMU host with permissions preserved. See the [optional Iroh voice
bundle](../../iroh/ROOT.md), [private board inputs](../README.md#private-board-inputs)
and [Wi-Fi experiment](../../wifi/mobile/). Only the private apps profile
with both owner firmware directories and verified regulatory files
installs the Wi-Fi helper. Nothing enables it at boot.

## What a successful test proves

The automated check starts both PIN-locked desktops and runs the installed
chat cores as the handset user on the virtual LAN. It checks rejected
requests, pre-acceptance send rejection, bidirectional Unicode text,
4,096-byte receipts and reconnection. It leaves the UI untouched.
The screenshots show a separate run through the GTK controls, including
permission to connect, refusal, acceptance and replies in both directions.

A [package handoff test](../HANDOFF.md) also extracted the kernel and
ramdisks from the unsigned Pixel 8a package, rejected two invalid uploads,
verified a 922,497,024-byte RAM root and reached Manjaro with systemd 255
under QEMU. The desktop and board tests used the same root with separate
loader identities. The older hardware loader pins its original image.
A new root requires its matching loader. There is no standalone phone
installer, persistent storage, proven Wi-Fi association, SIM data or
working carrier calling in this build.
