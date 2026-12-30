# Manjaro Mobile Chat for GTK 3

Mobile Chat is a foreground, one-to-one text app for two devices on a
private IPv4 network. It uses the [shared chat core](../API.md). No Internet
service, account, contact discovery, background delivery or phone service
is involved.

## Use

1. Open **Mobile Chat** on both devices. Pick the local address for the
   shared Wi-Fi or USB network, then tap **Start sharing**. If there is no
   eligible address, join a private network and tap **Refresh addresses**.
2. One person taps **Copy invite** and shares it privately. The other taps
   **Paste**, then **Connect**. Only one person needs to send an invite.
   **Show QR** is available when the local QR encoder is installed. The
   Linux app accepts invite text and does not access a camera.
3. Compare the full IDs over another trusted channel. **Copy** gives the
   exact ID without spaces. Accept the matching request within 60 seconds
   or tap **Decline**. You can reopen **Compare IDs** during the chat.
4. Send up to 4,096 UTF-8 bytes per message. **Delivered** means the other
   device acknowledged receipt. It says nothing about whether anyone read it.
5. **Disconnect** clears the conversation and leaves the same invite active.
   **Stop** or closing the window ends sharing. Restart to get a new invite.

The app keeps up to 100 messages in memory during a chat. It writes no chat
log or history. Other apps or clipboard managers may retain copied text.
The shared core keeps a private identity file with mode `0600` inside
`$XDG_STATE_HOME/mm-chat` or `~/.local/state/mm-chat` (mode `0700`).
Never share or back up this file. On RAM-only systems the identity changes
after reboot.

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

The optional `--loopback` flag offers only `127.0.0.1` for local testing.
The normal picker lists assigned RFC 1918 and eligible IPv4 link-local
addresses. Both modes require an explicit tap to start.
