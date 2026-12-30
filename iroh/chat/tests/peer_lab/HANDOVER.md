# Optional live route change

This experiment interrupts UDP midway through a single accepted chat in
the [offline lab](README.md). Run it separately from the four-session
suite. Use the same private test helper, relay executable and unprivileged
Linux setup. Start with text only.

```sh
python3 -IB iroh/chat/tests/peer_lab/test_handover.py
python3 -IB iroh/chat/tests/peer_lab/handover.py \
    "$lab/target/debug/mm-chat-peer-lab" /absolute/path/to/iroh-relay --restore
```

With a voice-enabled test build, add `--voice` to hold one synthetic call
through the direct-to-relay transition. No audio hardware is accessed.
The runner has a 170-second deadline. It uses the original namespace and
loopback guards. The new network namespace disappears on exit.

## Optional loopback delay

To add delay, append `--delay-ms 30`, `--delay-ms 55` or `--delay-ms 75`.
The default adds no delay. This option needs Linux `tc` and kernel support
for `netem`. After the first direct text exchange and before starting any
call, the runner rechecks namespace isolation and applies a fixed delay to
all traffic leaving `lo`. This includes UDP, TCP and the local relay's
control and metrics traffic. Each hop incurs the delay, so a relayed
message can see twice the requested delay or more. Path selection, audio
gaps, measurement timing and whether direct routing returns can all change.
The delay stays in effect during `--restore` and ends with the namespace.

## What counts as a transition

1. Both peers must select direct paths and acknowledge text. The relay must
   have two bootstrap clients and two fresh session clients.
2. Prohibit IPv4 and IPv6 UDP, verify the prohibitions and send simultaneous
   probes. Require both messages, both receipts and both selected **relay**
   paths within 27 seconds. A disconnect, new connection, identity change or
   change in the relay's cumulative accept or disconnect counters fails.
3. Exchange two more messages of 4,096 bytes each. Check exact contents,
   receipts and at least 8,192 additional bytes in both the server's receive
   and send counters. With voice enabled, keep the call active through these
   receipts. The answering side hangs up and both sides must return to ready.
4. Optional `--restore` restores the namespace's local routing after any
   call ends. It observes path selection for up to 20 seconds in the same
   chat. Continued delivery and unchanged registrations are required.
   Check the printed direct and relay counts to see if direct selection
   returned. Remaining on a working relay is an allowed result here.

## Reading the audio measurements

The caller sends direction 1 and the answering peer sends direction 2.
Each direction sends synthetic 20 ms PCM frames. The lossless first sample
of each IMA ADPCM frame carries a signed marker. The test verifies that
marker, playback sequence, session, call and correlation with the original
synthetic signal. It keeps streaming while a worker changes the IP rules.

The direct baseline lasts 1.2 seconds. After both paths report relay and
the probe receipts arrive, recovery is measured for 2.5 seconds. Each
direction needs at least 25 fresh frames in each of those two windows and
a fresh arrival within the final half-second. No minimum applies while
paths are changing. Speech generation then pauses for the text byte check.

* `direct`, `changing` and `relay` count validated frames by the stage at
  which they were sent. Frames arriving over 750 ms late count only as
  `late`.
* `max_interval_ms` is the longest interval between successive timely
  helper outputs observed by Python. `max_skipped` counts skipped synthetic
  markers in the largest such run. These measures include scheduling and
  playout effects and cannot isolate transport loss.
* `since_last_ms` and `trailing_frames` describe the unfinished interval
  at the end of measurement or an early failure. A call can time out before
  a second arrival completes a gap.

One ARM64 baseline with Iroh 1.7's default path timers passed text including
direct restoration. Its held-call attempt reported a voice timeout 7,009 ms
after the call started, 5,804 ms after UDP interruption began. The voice
protocol expects remote heartbeats within seven seconds. A later path
change cannot revive a call that already ended. Interpret results against
the tested helper's path timers. Even a successful recovery permits a gap.

## ARM64 recovery measurements

With the [shorter IP timers](../../PEER.md#what-happens-on-the-wire)
and the same seven-second call deadline, these four runs all recovered
the active call on a relay. The two peers exchanged a full-size message
in each direction over that relay, hung up, then exchanged messages after
UDP was restored. The table gives one run per setting with synthetic
samples in an isolated Linux network namespace. The largest gap is the
larger of the two `max_interval_ms` values. Probe time includes the
250 ms quiet check.

| Added delay per loopback traversal | Relay probes and route selected | Largest audio gap | Final selected paths |
| ---: | ---: | ---: | --- |
| 0 ms | 1,830 ms | 1,501 ms | Both direct |
| 30 ms | 2,223 ms | 1,557 ms | Both direct |
| 55 ms | 2,593 ms | 1,596 ms | Both relay |
| 75 ms | 2,847 ms | 1,640 ms | Both relay |

The text-only helper with no added delay took 5,338 ms for both relay
probes and route selection. Both paths returned to direct. These are
observations from one machine. Switching Wi-Fi networks, changing carrier
coverage and losing Internet access entirely are separate experiments.
