# Simulated SIT bearer with a two-way Opus call

On a Debian 13 ARM64 guest, the pinned SIT helper selected **rmnet1** for
synthetic CID 1 after rmnet0 failed. The Linux routing table, a private DNS
exchange and a file-audio SIP call all used that link. This is an IP-layer
test over Ethernet veth pairs. The [Pixel CPIF integration gaps](../contract/README.md)
remain open. The run used no phone, modem, raw-IP driver, SIM, carrier,
radio, physical audio or external network.

## Reproduce

Use an unprivileged account on a Linux test guest with Python 3.12 or newer,
util-linux, coreutils, iproute2, iputils-ping, SoX, espeak-ng and Baresip
with uuid, aufile, sndfile, opus, account and menu modules in
`/usr/lib/baresip/modules`. The kernel needs unprivileged user namespaces,
mount, network and PID namespaces, veth and TBF support. The tested versions
were Python 3.13.5, iproute2 6.15.0 and Baresip 1.1.0.

Run from a writable repository root using an existing Omamobile checkout
at `a82ee83a248784fe6cb8bd1c4b726eae1473d6e9`. The script checks SHA-256
pins for the helper and its four local imports before loading private
copies of their source bytes. No installation or download runs here.

```sh
cellular/bearer/test-bearer.sh "$OMAMOBILE_SRC/packages/omamobile-modem-sit/lib"
```

The launcher rejects root and uses one allowed CPU. It starts with only
loopback and a private mount of tmpfs over `/run` to isolate namespace
handles and system bus sockets. Both ends of each veth are created inside
the test. The peer has no default route. There is no host bridge or host
interface configuration. The launcher has no privileged fallback.
Temporary profiles, audio, logs, state and resolver files live in a private
directory under the working directory and are removed on normal completion
or Python exceptions. Namespace handles and links disappear with the
process tree. The final success line begins with `PASS simulated bearer only`.

## What the test verifies

1. `configuration()` parses an invented 132-byte active IPv4 response
   with CID 1. `find_device(..., probe=...)` uses its upstream injection
   point to run a real `ping -I` against only `10.90.0.2`. The built-in
   public probes never run. With both candidates silent, the test requires
   both attempts to fail, both links to return down and unaddressed, the
   ownership record to disappear and a UDP route lookup to fail.
2. The peer receives `10.90.0.2/30`. The same helper retries rmnet0,
   rolls it back and selects rmnet1. The client has `10.90.0.1/32` and
   exactly one main IPv4 route, a metric-700 default on rmnet1. The
   kernel's route lookup must choose that device and source.
3. The helper's `Resolver` writes a temporary file. A fixture reads its
   nameserver and exchanges one DNS A question for `bob.akita.test` and
   a checked reply over UDP port 53. Only the expected private address can
   be passed to Baresip. This bypasses system DNS, leaves `/etc/resolv.conf`
   untouched and does not exercise resolved, SITD, MMD or the service watch loop.
4. Two Baresip processes use numerical private SIP endpoints with
   registration disabled. The [stimulus generator](../../voip/scripts/make-stimuli.py)
   supplies speech and separate marker tones. Each veth egress uses a
   48 kbit/s token bucket with a 12 kB burst and 200 ms latency setting.
   The [codec validator](../../voip/scripts/validate-codec-bandwidth.py)
   checks call establishment, SDP, decoded speech energy and the far-end
   marker frequencies. The lab also checks bidirectional audio rates and
   traffic counters. Finally, `Resolver.restore()` and `clear_stale()`
   restore the fixture and remove the route, address and record. The
   private peer must again be unreachable.

## One measured run

| Endpoint | Decoded mono at 48 kHz | Far-end marker (Hz) | Audio transmit / receive | Egress packets / TBF drops |
| --- | ---: | --- | --- | --- |
| Alice on rmnet1 | 11.88 s | 770 + 1336 | 16 / 16 kbit/s | 613 / 0 |
| Bob on uplink | 11.84 s | 697 + 1209 | 16 / 16 kbit/s | 613 / 0 |

Average egress including signaling over the 14-second measurement window
was 33.65 and 33.76 kbit/s. TBF counters describe these two queues only.
The test establishes no carrier coverage, cellular quality or hardware
call readiness.
