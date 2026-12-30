# Manjaro Mobile Chat API v1

Each client uses the same Rust library. The ABI is in [mm_chat.h](mm_chat.h).
One foreground endpoint, one peer at a time. All strings are UTF-8 JSON.
Never log identities, tickets, keys, paths, or messages. No recorded history.
Messages are plain text. Ignore unknown event fields. No server or Internet
access is necessary on the same private IPv4 network.

For the opt-in `voice` feature see [Voice Lab](VOICE.md). Its new commands
and events require a voice build. A local start takes `"voice":true`.
An Internet start (`relay` or `peer`) takes `"relay_voice":true` only after
separate permission for that sharing session. Local and Internet flags
are mutually exclusive and valid only in their respective modes. Omit
both for the standard text-only contract below.

## Starting a local endpoint

Call `mm_start` with `{"type":"start","dir":"/private/app/mm-chat","bind":"192.168.1.23","port":0}`.
Use an existing private directory owned by this app, mode 0700. Use a stable
path. The core creates the local key file there. Never share or back it up.
Choose the local Wi-Fi/LAN or USB address in the app. Only RFC1918, IPv4
link-local and 127.0.0.1 are supported by default. Zero picks a free UDP
port. Users explicitly start sharing. A test can bind loopback. The Linux
executable `mm-chat --stdio` accepts this as its first line. Then each
line is one command and stdout carries one event per line, with no banner.

## Starting an Internet endpoint

For relay-only chat use
`{"type":"start","profile":"relay","dir":"/private/app/mm-chat-relay"}`.
Require a deliberate Internet relay selection and start after showing
the privacy notice. Never switch profiles automatically. Use another
private directory. Relay mode uses a separate key file, `relay-identity`.
Bind and port fields are forbidden. Both people must choose the same mode.

This mode connects to Iroh's public test relays via the system
resolver. It disables direct IP transports and public address lookup.
The relay can observe source IPs, endpoint IDs, traffic timing and volume.
Either start can fail. The initial relay registration deadline is 12 seconds.
A relay ready event has the form
`{"type":"ready","profile":"relay","id":"…","relay":"hostname","invite":"mmr1.…"}`
with no `addr`. Look up the current hostname for display only. Do not construct
a connection from that field. When startup fails or the advertised relay
is lost, expect `relay_unavailable` or `relay_lost` in an error event,
then `stopped`. Stop the controller and let the user choose a new start.

## Internet peer mode

Use `{"type":"start","profile":"peer","dir":"/private/app/mm-chat-relay"}`
only after **Try a direct connection** and an explicit start. Explain
that n0 sees relay metadata and that both participants may learn each
other's public and local IP addresses after Connect and Accept, even
if the result is relayed. The option defaults to off. Clear it when
sharing stops. Require a separate choice for optional Internet calls.

Keep the Internet identity and private directory above. No `bind` or
`port`. Require a ready event with `"profile":"peer"`, `"relay"` and a
fresh `mmp1.` invite, without `addr`. Reject `mmr1.` and `mm1.` inputs.
Both people need matching clients. Never rewrite prefixes or retry in
a different mode. The [wire protocol](PEER.md#what-happens-on-the-wire)
allows up to 28 seconds for a second connection after approval. Keep
Disconnect and Stop available. Invitation relay loss before the switch
ends sharing. An independent chat can finish after that loss, then the
expired invitation is retired.

After `connected`, show **Checking** until a current `path` event is
available. Route events are advisory and can arrive during text or
audio. Match `peer` against the accepted long-lived ID. Ignore unrelated
events, map missing or unknown routes to Checking and clear the route
on disconnect. A route change cannot accept a request or authorize a
call. No new invite, transcript reset or audio restart is required.

## Shared interface

- `mm_command` accepts one command per call. Both it and `mm_start` return
  0 if queued and nonzero on immediate failure.
- `mm_poll` returns one allocated event or NULL when empty. Poll every
  50–150 ms while active. Release non-NULL strings with `mm_free`.
- On Apple platforms, `mm_qr_decode(pixels, count, width, height)` scans
  packed 8-bit grayscale pixels locally. Both dimensions must be 64–2,048
  and the buffer must hold exactly `width * height` bytes. It returns a
  printable ASCII string for one detected code, otherwise NULL. Release
  non-NULL strings with `mm_free`. Treat the text as untrusted input and
  validate the invitation and sharing session before use. This helper
  has no stdio command and never starts a connection.
- `mm_stop` shuts down the endpoint. Call off the UI thread when leaving.
  On stdio use `{"type":"stop"}` or close stdin.

## Commands

| JSON | Meaning |
| --- | --- |
| `{"type":"connect","invite":"…"}` | Dial a peer with the invite they shared |
| `{"type":"accept","peer":"…"}` | Accept the pending request from this exact ID |
| `{"type":"decline","peer":"…"}` | Decline that request |
| `{"type":"send","tag":1,"text":"Hello"}` | Send 1–4096 UTF-8 bytes, non-blank. Increment the positive integer tag for each message, maximum 2147483647 |
| `{"type":"disconnect"}` | Cancel or end the current connection |

## Events

| JSON | Meaning |
| --- | --- |
| `{"type":"ready","id":"…","addr":"192.168.1.23:7778","invite":"…"}` | This endpoint is ready. Offer copy or share of this opaque invite, plus a full peer ID for comparison |
| `{"type":"connecting","peer":"…"}` | Dialing the pinned ID from the invite |
| `{"type":"incoming","peer":"…"}` | Ask the person to compare the sender ID with their friend's device, and accept or decline |
| `{"type":"connected","peer":"…"}` | Both sides have accepted |
| `{"type":"path","peer":"…","route":"direct"}` | Only in peer mode, current selected route is `direct`, `relay` or `checking` |
| `{"type":"message","peer":"…","text":"Hello","tag":1}` | Incoming plain text |
| `{"type":"delivered","tag":1}` | Peer core received and acknowledged a message, not a read receipt |
| `{"type":"disconnected","reason":"…"}` | Conversation or attempt ended. Reuse the invite only while the original listener remains available |
| `{"type":"error","code":"…"}` | Local failure or invalid command. Startup errors need stop then restart |
| `{"type":"stopped"}` | Endpoint closed |

IDs are 64 lowercase hexadecimal digits. The invite includes the remote ID,
a fresh random token and either the LAN address or the exact URL of a
configured relay. The core rejects unknown relay URLs and cross-mode
invites before dialing. Exchange it privately. A new connection always needs
explicit consent. Compare the full peer ID using a separate trusted channel.
The session is foreground only. No background delivery, attachment storage,
phone numbers, automatic discovery, carrier voice or emergency service.

Invites are opaque ASCII strings of at most 256 bytes. Trim surrounding
whitespace on paste. Only LF and tab are accepted as control characters
in text. Normalize CRLF to LF before sending. If a connect fails, times out,
or either side declines or disconnects, both return to listening with a
`disconnected` event. Validation errors produce `error` without a state
change. Codes include `invalid_invite`, `self_peer`, `invalid_text`,
`invalid_tag`, `invalid_command`, `not_connected`, `wrong_peer`,
`busy`, `invalid_start`, `identity_failed` and `bind_failed`.
Disconnect reasons include `cancelled`, `declined`, `ended`, `timeout`,
`unreachable`, `lost`, `busy` and `protocol`. Unknown codes can be
shown as a generic failure. Decline/accept timeout is 60 seconds.
