# Synthetic Iroh peer

`peer.py` runs two ten-second calls, switching the caller on the second
call. The controller supplies a synthetic waveform to each endpoint over
private pipes. Each peer uses the [Opus codec](../client/voice.py) and
[direct Iroh transport](../transport/README.md). It never starts the live
voice workers, accesses ALSA, opens a microphone or plays audio.

## Test a running Pixel 8a RAM lab from macOS

Use the current checkout and the private Akita board directory matching the
running Manjaro RAM root. The [Iroh helper and app](../ROOT.md) must already
be present in that root. Check the [USB NCM prerequisites](../../native/USB.md)
for `--mac-auto-link-local` and `--mac-usb-ncm`. Use the single active,
verified USB adapter with a direct link-local route. The host must have the
pinned SSH identity for this board. The probe does not boot or flash a phone.

Use a trusted **native macOS** [transport build](../build/MAC.md)
on the Mac. The Linux ARM64 binary belongs on the board. Install Homebrew
Opus and `espeak-ng` on the Mac. Run these commands from the repository root
as a normal user. Substitute the private board directory, the matching
interface and the absolute path to the native helper.

```sh
umask 077
work=$(mktemp -d)
python3 -m venv "$work/venv"
py="$work/venv/bin/python"
"$py" -m pip install numpy scipy pystoi
python3 voip/scripts/make-stimuli.py --iroh "$work/synthetic"
```

Continue only if the generator prints **yes**. Use only these generated
samples. Each file starts with its own two-frequency marker followed by
a gap and synthetic speech. A tone-only fallback cannot validate speech.

```sh
"$py" -I -B iroh/probe/usb.py /private/board \
    --interface en17 --helper /private/build/akita-iroh \
    --samples "$work/synthetic"
```

For each ten-second media stream, the controller requires 490 of 500
frames or better, a first-to-last arrival span of 9.5 to 10.5 seconds,
cross-correlation of at least 0.74 after alignment and STOI above 0.90.
It compares the received signal to the other endpoint's speech from
2.2 s to 7.725 s, excluding the lead-in tones. The allowable alignment
adjustment is 30 ms. These are lab regression thresholds. They do not
predict acoustic quality or performance on a wireless link.

The host checks the two synthetic marker pairs and following gaps,
rejects the tone-only fallback and wrong sample formats, and requires
owner-only input files with one hard link. Those checks cannot establish the origin
of arbitrary audio. Always generate fresh synthetic fixtures. See the
[real handset measurements](../../docs/AKITA-HARDWARE.md).

## Launch contract

Use a non-root account on little-endian Linux or macOS with Python 3.10+
and libopus. The controller must verify the helper, the Python module and
the remote host through a trusted channel. Use absolute paths to regular
files owned by the running user or root. Symlinks at the file names,
group or world write permissions and set-ID bits are rejected. The helper
must be executable. `voice.py` is executable Python code. File mode checks
alone cannot establish its provenance.

For each peer the controller launches the following argument vector, with
private stdin and stdout pipes. Use `dial` on the first peer and `answer`
on the second. The same script can be passed to Python with `-c`.

```sh
python3 -I -B -u iroh/probe/peer.py \
    --helper "$ABSOLUTE_HELPER" --voice "$ABSOLUTE_VOICE_PY" --first dial
```

By default the two addresses must be distinct usable IPv4 link-local
addresses in `169.254.1.0` through `169.254.254.255`. Both use UDP 7777.
The controller is responsible for verifying interface selection and routing.
The script never configures interfaces or enables discovery or relays.

For local testing, add `--loopback` to **both** commands and supply
`127.0.0.1` for both addresses. The endpoint that dials first binds UDP
17771 and the other binds 17772. Keep those ports free. The
[Mac sandbox caveat](../transport/README.md) also applies here.

## Controller protocol

Each JSON message ends with LF. Keep the pipes open throughout both calls.
Set a line limit of at least 256 KiB on the controller's reader and drain both
processes concurrently. A `closed` event contains plaintext decoded samples.
Do not log the streams or use personal recordings.

1. Read `{"phase":"public","identity":"…"}` from both peers. Verify that the
   IDs are distinct strings of 64 lowercase hexadecimal characters. Each
   endpoint generates its own key in a private temporary directory. Only
   its public ID crosses the control pipe. The secret file is unlinked once
   the helper has loaded it. Temporary files are cleaned up on normal exit
   and handled errors.
2. Send one JSON object per endpoint with exactly four string fields.
   `peer` is the other endpoint's public ID. `source` and `target` are the
   local and remote IPv4 literals without ports. `input` is standard padded
   Base64 encoding of exactly 160,000 bytes of mono 8 kHz signed 16-bit
   little-endian raw PCM. The same signal is sent during both calls.
3. Wait for `{"phase":"ready"}` from both peers. Write the
   literal line `go` followed by LF to both peers. After the encrypted
   connection, call and answer, each reports `{"phase":"active","dial":true}`
   or the equivalent with `false` on the answering side.
4. Wait for both `closed` events. Send `go` followed by LF to both peers
   again. Check that the `dial` flags reverse on both `active` and `closed`.
   Wait for both processes to exit successfully after call two. A timeout,
   unexpected event or nonzero exit fails the test.

A `closed` event has exactly these fields.

| Field | Meaning |
| --- | --- |
| `phase`, `dial` | `closed` and whether this endpoint initiated the call |
| `got`, `count` | Distinct received media frames and 500 expected frames |
| `codec` | `opus` |
| `peak_gap_ms` | Largest interval between local reads of consecutive media messages |
| `seconds` | Elapsed time from the first to the last media arrival |
| `pcm` | Base64 of 160,000 decoded bytes from the remote peer |

The endpoint validates the [packet header](../AUDIO.md), sequence range,
uniqueness and Opus duration. It decodes in sequence order and requests
Opus loss concealment for missing frames. The host should check delivery
counts and compare decoded speech with the **other** endpoint's input.
Inter-arrival times include local scheduling. This test cannot establish
acoustic performance, headset support or mouth-to-ear latency.

Configuration and each `go` have a 20-second deadline. Each call has a
25-second limit. Helper control reads and pipe writes also have deadlines.
On failure the process emits a short diagnostic to stderr and exits nonzero.
If either endpoint fails, the controller should terminate and reap both
processes. A hard kill or power loss before readiness can interrupt normal
temporary directory cleanup. Use a private memory-backed temporary location
where available.

## Offline tests

From the repository root, run `python3 -B iroh/tests/test_probe_peer.py -v`.
The tests use private pipes, simulated packet loss and actual in-memory
Opus coding. They require no connected device or live network path.
