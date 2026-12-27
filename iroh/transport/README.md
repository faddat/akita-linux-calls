# akita-iroh

A Unix helper for a single paired voice peer. The controller handles ringing,
answering, audio devices, Opus, sequencing and playout. This process owns the
Iroh endpoint and persists across calls. Each new call gets its own QUIC
connection.

## Build and exercise the helper

Use Rust 1.91 or newer and Python 3. Run in this directory.

```sh
cargo build --release --locked
cargo test --locked
python3 tests/loopback.py "${CARGO_TARGET_DIR:-target}/release/akita-iroh"
```

The Python test creates temporary identities and binds only IPv4 loopback.
It checks unsafe keys, malformed input, rejection of an unpaired identity,
cancellation, control ordering, audio in both directions, disconnect and redial.
It never configures a relay. A restricted macOS sandbox may prohibit the BSD
route monitor required by Iroh's `netwatch` dependency. In that case the
unmodified helper fails startup with `bind_failed` even for loopback. Run the
process test in the Linux guest.

## Pairing

Create a private directory per endpoint outside the source tree. Run keygen
once per endpoint, as the account that will run the helper.

```sh
install -d -m 0700 "$HOME/.local/state/akita-iroh"
key="$HOME/.local/state/akita-iroh/identity"
akita-iroh keygen --key "$key"
```

The only output on success is the public 64-character lowercase hex endpoint
ID and a newline. Exchange and verify these public IDs through a trusted
channel. Keep the 32-byte secret key private. Keygen creates a new file with
mode 0600 and refuses to overwrite an existing file. The reader requires a
regular, single-link, non-symlink file owned by the effective user, with mode
0600 or 0400.

For two endpoints on the same host, start the first with the other endpoint's
ID in `PEER_ID`. On the second, use its own key, swap the two ports and set
`PEER_ID` to the first endpoint's ID.

```sh
akita-iroh run --key "$key" --peer-id "$PEER_ID" \
    --bind 127.0.0.1:39001 --peer-addr 127.0.0.1:39002
```

Across two guests use their reachable numeric IP addresses and UDP ports.
Use bracketed IPv6 addresses with ports. A wildcard bind listens on every
interface in that address family. `--peer-addr` specifies a dialing route.
The authenticated endpoint ID is the access check, independent of source
address and port. Neither endpoint accepts changes to the peer identity over
stdin.

## Controller interface

Use private pipes and keep reading stdout. Each command is one UTF-8 JSON
object followed by LF. The maximum input line is 1024 bytes excluding LF.
Wait for `ready` before sending commands. The calling side sends `connect`,
waits for `connected` and then sends the `call` token. The receiving controller
decides when to answer and when audio may flow. For example, these are
individual commands at different points during a call.

```jsonl
{"type":"connect"}
{"type":"control","data":"call"}
{"type":"audio","data":"AQID"}
{"type":"control","data":"hangup"}
{"type":"disconnect"}
{"type":"quit"}
```

Control data may be `call`, `answer`, `decline`, `hangup`, `busy`, `ping` or
`pong`. Each audio message is standard padded Base64 for one opaque 1–512 byte
datagram. No audio is recorded. The controller should discard late media and
handle packet loss and reordering. Control and audio have independent delivery
ordering.

Example stdout event shapes are shown below. The incoming endpoint receives
`"incoming":true`.

```jsonl
{"type":"ready"}
{"type":"connected","incoming":false}
{"type":"control","data":"answer"}
{"type":"audio","data":"AQID"}
{"type":"disconnected"}
{"type":"error","data":"not_connected"}
```

* `disconnect` cancels a pending dial or ends the active session. It is harmless
  when idle. A peer finishing its stream also ends the session. Wait for
  `disconnected` before redialing. `quit` or stdin EOF shuts down the process.
* `connect_failed` and `session_failed` precede `disconnected`. A rejected
  incoming identity causes no event at the listening controller. The outgoing
  handshake has an eight-second deadline.
* `bad_command`, `bad_audio`, `bad_control`, `not_connected` and
  `already_connected` reject a command and leave the current session in place.
* Startup failures exit nonzero with a short diagnostic token on stderr.
  Keep the pipes local. They carry plaintext media and signaling.

## Network behavior and wire format

The [Iroh minimal preset](https://docs.rs/iroh/1.7.0/iroh/endpoint/presets/struct.Minimal.html)
uses no address publication or lookup. The helper clears both default IP
sockets, binds one socket, disables port mapping and configures no relays or
DNS servers in direct mode. It authenticates the expected peer after the TLS
handshake before admitting application data. Network observers can still see
IP addresses, traffic timing and packet sizes.

An optional `--relay-url` explicitly enables one HTTPS Iroh relay and system
DNS for its hostname, with no fallback nameservers. This requires a relay
supporting protocol v3. Configure the same relay on both ends. In this mode
`--peer-addr` may be omitted. The relay can observe endpoint and traffic
metadata. Public relays and internet connectivity are outside the loopback
test.

The ALPN is `akita/voice/1`. The initiator opens one bidirectional stream and
writes byte `0xa1`. The receiver replies with the same byte. Each subsequent
stream byte represents a control token numbered 1–7 in the order listed above.
After a local disconnect the helper allows up to 1.5 seconds for both stream
directions to finish before closing the connection. Each media payload uses
one unreliable [QUIC datagram](https://docs.rs/iroh/1.7.0/iroh/endpoint/struct.Connection.html#method.send_datagram)
with the original binary bytes.
