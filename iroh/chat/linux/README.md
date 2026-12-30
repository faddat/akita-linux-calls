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
  the privacy notice, then tap **Start via relay**. Only this action
  starts a connection to n0’s public relay service. No local IP selection
  is needed. The relay can see your IP address, endpoint ID, traffic timing
  and volume. Messages are encrypted end to end. The header shows the
  active mode and the sharing screen identifies the relay.

The modes have different IDs and invites. If the relay is unavailable or
disconnects, the app ends sharing and returns to **Local network**. To retry,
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
