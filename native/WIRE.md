# Weak-link tests for the private QEMU LAN

`wire.py` relays complete Ethernet frames between the two virtual handsets.
Only the private LAN passes through it. The separate management channel stays
available during an outage. The helper opens two local UNIX stream sockets
and never opens an IP socket, host interface, bridge or tap. It records
aggregate counts only.

## Run a call with impairment

From the repository root, use a fresh private lab folder and a trusted
ARM64 helper as described in the [lab instructions](README.md).

```sh
python3 native/lab.py "$LAB" --mobile --iroh "$IROH" \
    --delay-ms 35,55 --loss-every 37,29
```

Either option enables the helper, even when explicitly set to zero. Omitting
both keeps the usual direct QEMU link. An omitted setting defaults to zero.
A single integer applies independently in both directions. For two integers,
the first applies from guest one to two and the second from two to one.

* `--delay-ms` adds a fixed one-way delay of 0–5000 ms after a complete frame
  arrives. The example adds at least 90 ms to a round trip. Scheduling and
  guest processing can add more.
* `--loss-every` drops each Nth received frame per direction. Zero disables
  periodic loss, one drops every frame, and the maximum is 1,000,000. The
  example drops frames 37, 74 and so on in the first direction and frames 29,
  58 and so on in reverse. Counting starts with the LAN connection. ARP,
  protocol handshakes, acknowledgements and retransmissions all count.

Try a call and reverse dial with both settings zero before adding delay or
loss. For an outage test, launch with at least one option, establish a call
and run these commands in a separate terminal. The flag must be an owned,
private, regular file. Its contents are never read.

```sh
cd "$LAB"
python3 -c 'from pathlib import Path; Path("wire.off").touch(mode=0o600, exist_ok=False)'
python3 -m json.tool wire.json
```

Wait until `blackout` is true. Both directions now drop frames. Watch the
call state as heartbeats expire. Remove the flag to restore the LAN, wait for
`blackout` to become false and redial.

```sh
rm wire.off
python3 -m json.tool wire.json
```

The helper checks the flag each event-loop turn, with a maximum idle poll
interval of 25 ms. During blackout it discards queued frames and frames
arriving across the transition. Bytes already sent to a socket cannot be
recalled. If a stream write was partial, its remaining bytes pause and finish
on recovery to preserve the next frame boundary. No new writes start while
blackout is active. Periodic loss counting continues during an outage.

## Read the counters

The mode-0600 `wire.json` snapshot is atomically replaced about every 250 ms
while active and on state changes. `state` is `waiting`, `active`, `stopped`
or `error`. The top-level `blackout` is a Boolean. Each of `one_to_two`
and `two_to_one` includes the selected `delay_ms`, `loss_every` and these
totals.

| Field | Meaning |
| --- | --- |
| `received` | Complete frames read from the source |
| `forwarded` | Whole frames written to the destination socket |
| `forwarded_bytes` | Forwarded Ethernet bytes excluding stream length headers |
| `lost` | Frames skipped by the periodic rule |
| `blackout` | Frames discarded for the outage, including queued frames |
| `overflow` | New frames dropped when the queue is full |
| `queued` | Frames still pending, including any unfinished write |

Each direction holds at most 1,024 queued frames and 1 MiB of framed data,
plus bounded input reassembly. On shutdown, `queued` shows the pending
frames abandoned at that point. These counters establish link behavior.
Measure decoded call audio separately in the guests.

The helper rejects pre-existing `wire.sock`, `wire.off` or `wire.json`,
including dangling links. It removes its own socket on normal termination and
leaves the report in place. **Reusing a previous report is unsupported.**
Use a fresh folder for the next run, or move the previous report out of the
folder once both guests and the helper have stopped. A changed, missing or
linked report during a run causes the helper to stop.

## Implementation and offline tests

The launcher starts guest one with
`stream,id=lan,addr.type=unix,addr.path=calls.sock,server=on`. After that
socket appears, it starts `wire.py` in the same owned mode-0700 directory
and waits for `wire.sock`. Guest two uses
`stream,id=lan,addr.type=unix,addr.path=wire.sock,server=off`.
Both socket paths are fixed. The standalone helper accepts the same two
impairment flags. EOF or SIGTERM ends the helper.

QEMU documents the [UNIX stream backend](https://www.qemu.org/docs/master/system/invocation.html)
and implements [length-prefixed frames](https://gitlab.com/qemu-project/qemu/-/blob/master/net/stream_data.c)
with [stream reassembly](https://gitlab.com/qemu-project/qemu/-/blob/master/net/net.c).
Each record has a big-endian 32-bit length followed by that many bytes.
The helper rejects zero lengths, truncated records and lengths above QEMU's
[`NET_BUFSIZE`](https://gitlab.com/qemu-project/qemu/-/blob/master/include/net/net.h)
of 69,632 bytes.

Run the synthetic socket and framing tests without starting guests.

```sh
python3 -B -m unittest discover -s native/tests -p test_wire.py -v
```

## Outage and redial

With an idle Iroh pair launched using the example impairment settings
above, run the following in the same Python environment as the
[speech checks](../iroh/). Set `SAMPLES` to the two synthetic stimuli
and choose a fresh output directory.

```sh
python3 native/test-outage.py "$LAB"
python3 native/test-ui.py "$LAB" "$OUT" --caller two --stimuli "$SAMPLES"
```

The outage test uses the QEMU displays to place and answer a call. It
first interrupts the link for about two seconds, checks for running ALSA
streams, then cuts the link until both clients return to idle. It requires
both directions to have lost traffic and all loopback streams to close.
It restores the link and checks for live listeners. The second command
initiates a fresh return call and checks the received speech. A separate
control connection remains available during the outage.

With 35 and 55 ms of added delay and every 37th and 29th Ethernet frame
dropped, the Akita pair scored 0.965 to 0.980 STOI across four one-way
synthetic speech samples. Mute suppressed outgoing audio, the other side
stayed audible on loopback, and a two-hop echo scored 0.961. On prolonged
loss we observed closed streams on both sides within 9.7 seconds. On a
mixed Husky and Komodo stage 1 pair they closed within 8.2 seconds.
The subsequent return calls scored 0.976 to 0.985 across all four samples.
These timings include control polling. An active stream during a brief
outage does not imply uninterrupted speech. The simulation does not
model radio conditions, network handovers or emergency service.
