# Direct Iroh calls on Manjaro ARM

One [physical Pixel 8a](../docs/AKITA-HARDWARE.md) completed two synthetic
Iroh calls with a Mac over USB. [Run the USB check](probe/) on a matching RAM boot.

Two Manjaro ARM guests can call each other over a private point-to-point
link. One ran the Pixel 8a kernel, the other the Pixel 9 Pro XL kernel.
Both used QEMU hardware. Each guest created its own private key and pinned
the other guest's public Iroh endpoint ID. Neither guest had an internet
route, a SIP listener or a relay configured.

<p>
  <img src="../docs/screens/iroh-ready.png" width="29%" alt="Alice's virtual dialer is ready to call Bob">
  <img src="../docs/screens/iroh-incoming.png" width="29%" alt="Bob can answer or decline the incoming Iroh call">
  <img src="../docs/screens/iroh-connected.png" width="29%" alt="Connected call with mute, timer and end call">
</p>

The Rust [transport](transport/) uses [Iroh](https://docs.rs/iroh/1.7.0/iroh/)
with a bidirectional QUIC stream for call control. [Opus audio](AUDIO.md)
travels in QUIC datagrams. The [GTK dialer](UI.md) rings before opening
audio. Either end can hang up. Muting sends silence while playback and
local capture continue. Each redial opens a new connection.

A direct call requires a working IP path. Discovery and public relays are
off in this profile. Iroh cannot provide coverage, register a SIM for
voice, or reach phone numbers or emergency dispatch.

To build the transport and headset dialer into a private Manjaro filesystem,
use [Iroh in the RAM root](ROOT.md). The virtual launcher provisions its
own copy. The [link tests](../native/WIRE.md) add delay, loss and outages.

## Run the virtual phones

Use a trusted [private lab build](../native/) and a Linux ARM64 helper.
On Apple Silicon, the [cross build](build/) creates a static binary. On
Linux ARM64, use the locked Rust build in [transport](transport/). Run
the following commands at the repo root. Keep private artifacts outside
the source checkout. Use the permissions from the build recipes.

```sh
umask 077
work=$(mktemp -d)
./iroh/build/build.sh "$work"
lab=/absolute/private/lab
python3 native/lab.py "$lab" --mobile --windows --iroh "$work/akita-iroh"
```

Wait until both screens show **Ready to call**. Tap **Call Bob** on the
first handset and **Answer** on the second. Use **End call** to return to
idle. These guests use ALSA loopback cards, so tapping the controls alone
does not make an audible sound. Use the [speech tests](../native/) below.
For a headless session, replace `--windows` with `--portrait`. Add
`--no-console` to exercise both SSH stages with `console=null`.

To mix builds, use [pair.py](../native/pair.py) to create a new private
directory before starting the launcher. This copies the selected guest
from each build with its kernel, root, compressed initramfs and SSH
identities. The source manifests must match, and the SSH keys must be
distinct. This is separate from the in-memory Iroh key exchange.

```sh
python3 native/pair.py /private/akita/lab /private/komodo/lab /private/mixed
```

With both phones idle, run the tests in a second terminal. Use the
[Python environment for scoring](../native/) with NumPy, SciPy and pystoi,
and `espeak-ng` for the two synthetic voices. Set `lab` to the directory
already running. Keep the output private.

```sh
umask 077
check=$(mktemp -d)
python3 voip/scripts/make-stimuli.py --iroh "$check/samples"
python3 native/test-ui.py "$lab" "$check/out" --stimuli "$check/samples"
python3 native/test-ui.py "$lab" "$check/back" --caller two --stimuli "$check/samples"
python3 native/test-ui.py "$lab" "$check/decline" --decline
python3 native/test-mute.py "$lab"
python3 native/echo.py "$lab" --stimuli "$check/samples"
```

## Evidence and limits

- Both directions passed the dual-tone, far-end speech correlation and
  intelligibility checks in an outgoing and a return call. A decline
  closed both streams. During mute the receiver RMS fell from over
  4,000 to below 1 while audio in the other direction continued. The
  two-hop synthetic echo also passed. These are virtual audio measurements.
- The [local relay experiment](relay/) tested a separate, explicitly
  configured relay and disposable trust root with UDP blocked. It used
  synthetic datagrams in a private Linux network namespace. It provides
  no evidence about a public relay, mobile NAT or voice in the field.
- The [private LAN mode](LAN.md) supports one pinned peer on the same
  IPv4 network and requires deliberate [USB headset selection](HEADSET.md).
  Its route and call logic passed in two guests with synthetic loopback
  audio injected by a test runner. The physical headset backend has only
  fixture and software-device tests. USB gadget mode for the loader and USB
  host mode for a headset can conflict on the same port.
- This project has no verified phone installation, microphone, Wi-Fi
  association, LTE bearer, carrier call or emergency-call capability.
