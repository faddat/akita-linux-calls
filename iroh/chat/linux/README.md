# Manjaro Mobile Chat for GTK 3

Mobile Chat uses the [shared core](../API.md) for one-to-one text while
the window is open. There are no accounts, contact discovery, background
delivery or phone services.

## Choose the same mode on both devices

- **Local network** is the default. Pick your device’s own address on
  the shared Wi-Fi or USB network and tap **Start sharing**. If no address
  appears, join a private network and tap **Refresh addresses**. This
  mode needs no Internet access and never switches to a relay.
- **Internet relay** requires Internet access. Select this mode, review
  the privacy notice, leave **Try a direct connection** off and tap
  **Start via relay** to keep traffic on n0’s public relay service. No local IP selection
  is needed. The relay can see your IP address, endpoint ID, traffic timing
  and volume. Messages are encrypted end to end. The header shows the
  active mode and the sharing screen identifies the relay.
- **[Internet peer mode](../PEER.md)** is an additional choice under
  **Internet relay**. Both people turn on **Try a direct connection**,
  then choose **Start with direct option**. Only do this with someone you
  trust with your public and local IP addresses. Exchange a fresh `mmp1.`
  invite. The conversation shows the current route. For a supported
  headset build, enable **Allow Internet test calls** after selecting
  the direct option and before starting. Changing the option clears
  call consent. The silent preview is local only.

All three modes have different invites. The two Internet modes share
one ID, separate from the local ID. Losing the relay ends a relay-only
share. An independent chat can continue until disconnect. To retry,
select **Internet relay** again, start sharing and exchange the new invite.

## Use

1. One person taps **Copy invite** and shares it privately. The other taps
   **Paste**, then **Connect**. Only one person needs to send an invite.
   **Show QR** is available when the local QR encoder is installed. The
   Linux app accepts invite text and does not access a camera.
2. Compare the full IDs over another trusted channel. **Copy** gives the
   exact ID without spaces. Accept the matching request within 60 seconds
   or tap **Decline**. You can reopen **Compare IDs** during the chat.
3. Send up to 4,096 UTF-8 bytes per message. **Delivered** means the other
   device acknowledged receipt. It says nothing about whether anyone read it.
4. **Disconnect** clears the conversation and leaves the same invite active.
   **Stop** or closing the window ends sharing. Restart to get a new invite.

The app keeps up to 100 messages in memory during a chat. It writes no chat
log or history. Other apps or clipboard managers may retain copied text.
The shared core keeps separate private identities in `mm-chat` for local
connections and `mm-chat-relay` for Internet relay connections. Both
directories are under `$XDG_STATE_HOME` or `~/.local/state`. The directories
use mode `0700` and each identity file uses `0600`. Never share or back up
these files. On RAM-only systems the IDs change after reboot.

## Install and test

Use Python 3.11+, PyGObject, GTK 3, the GdkPixbuf SVG loader and iproute2.
Optional `/usr/bin/qrencode` generates an in-memory image locally.

| Files | Install location |
| --- | --- |
| `app.py`, `chat.py`, `style.css`, `org.manjaro.MobileChat.svg` | `/usr/local/lib/akita/mm-chat/` |
| `org.manjaro.MobileChat.desktop` | `/usr/share/applications/` |
| Executable `mm-chat` built from the shared core | `/usr/local/bin/mm-chat` |

Run from the repository root with a custom helper, or run the offline
tests without a display or network.

```sh
python3 -I -B iroh/chat/linux/app.py --helper /absolute/path/to/mm-chat
python3 -I -B -m unittest discover -s iroh/tests -p 'test_chat_linux*.py'
```

The optional `--loopback` flag offers only `127.0.0.1` for local testing
and hides Internet relay mode. The normal local picker lists assigned
RFC 1918 and eligible IPv4 link-local addresses.

## Optional foreground voice lab

The desktop launcher and standard Compact images remain text-only. For the
[voice experiment](../VOICE.md), install `voice_lab.py` and `voice_alsa.py`
beside `app.py`. Use a separate trusted Linux build of `mm-chat` with
`--features voice`. The launcher checks for version 1 before opening the
lab. Both people need compatible clients. Use a matching current helper
for relay tests. Older builds may reject the start request.

Use Linux with USB host support, a duplex USB headset, Python `ctypes`,
`libasound.so.2` and the ALSA plug configuration. Connect your headset
before launching. Use a private Wi-Fi link on a phone whose USB port is
occupied by the headset. Start as the active desktop user.

```sh
python3 -IB iroh/chat/linux/app.py --voice --helper /absolute/path/to/voice/mm-chat
```

If multiple USB audio cards are connected, add `--headset-card N` with the
intended ALSA card index (0–31). The client pins one USB interface with
capture and playback at device 0, subdevice 0. It uses `plughw` to convert
between the headset format and 16 kHz mono PCM. A busy device, denied
permission or replacement headset can prevent a call. The app never
switches to the system microphone or speakers.

1. Start a **Local network** chat or a [relay test](../VOICE.md#test-across-networks).
   For the test, enable **Allow test calls over relay** on both devices
   before starting **Internet relay**. It resets when you stop sharing.
   Check both full IDs and accept the chat. Wait for **Call**. No audio
   stream opens during pairing. The silent preview remains local.
2. Choose **Call** on one side. The other person can **Answer** or
   **Decline** within 25 seconds. Call and Answer authorize microphone
   capture and playback once the core confirms both sides agreed.
3. **Mute** immediately suppresses outgoing speech. **Unmute** waits
   for confirmation. **End call** releases the streams and keeps the
   text conversation open. Keep the window active. Switching away ends
   a call or declines a ring. Audio never resumes automatically.

After five seconds without a fresh incoming frame, a note appears.
It clears when audio returns. A muted peer and a stalled media link
can both produce silence. The note does not end the call.

On Linux the helper and client share a monotonic clock. Outgoing audio
expires 80 ms after capture. Mute and hangup invalidate queued frames,
including any waiting at the pipe. A full pipe drops audio. Chat text
and call controls keep their order and have a two-second input deadline.
If the helper stops accepting commands, sharing stops.

This experiment cannot call telephone numbers or emergency services.
The app keeps no audio recordings. Hardware behavior depends on the
headset, driver and available permissions.

### Synthetic testing

Run the mocked tests from the repository root without GTK, ALSA or a network.

```sh
python3 -IB -m unittest discover -s iroh/chat/linux/tests
```

For an interactive test with a synthetic peer, run the test-only launcher
in an isolated Linux desktop or guest. It uses the actual GTK app and
voice-enabled core, with deterministic PCM in place of the ALSA adapter.

```sh
python3 -IB iroh/chat/linux/tests/synthetic_app.py --voice --helper /absolute/path/to/voice/mm-chat
```

The fixture reports fixed start, mute, first-frame and stop markers on
stdout. Unexpected input ends the test call. Use these fixtures only with
synthetic peers. The [silent QEMU pair](../../../native/compact/#silent-call-preview)
uses the frame generator in an isolated network. Hardware images omit it.

Three more checks run as an ordinary user in an isolated Linux guest.
The GTK checks need GTK 3, PyGObject, `xvfb-run`, `xauth`, `xdotool` and
`dbus-run-session`. The audio check needs libasound with the file and null plugins.

```sh
xvfb-run -a -s '-screen 0 360x720x24 -nolisten tcp' dbus-run-session -- \
  python3 -IB iroh/chat/linux/tests/relay_setup.py
python3 -IB iroh/chat/linux/tests/windows.py /absolute/path/to/voice/mm-chat
python3 -IB iroh/chat/linux/tests/alsa_null.py
```

The relay setup check runs the text, silent and headset interfaces on
private displays with mocked transport and audio. It checks that the
notice and controls fit or scroll into view, and that switching profiles,
stopping or failing to start clears the call choice. It never contacts a relay.

The window test runs two apps on private displays, accepts calls in both
directions and tests mute, text delivery and loss of focus. The ALSA test
feeds synthetic samples through private file and null PCMs. It exercises
the audio worker without selecting a device. USB routing, permissions and
real microphone and speaker performance still require hardware.
