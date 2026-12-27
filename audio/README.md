# Akita internal audio: capture-first profile

This directory contains experimental ALSA UCM2 profiles for the Pixel 8a's
internal microphones. The first bring-up candidate is the separate
capture-only profile under `ucm2/Google/akita-capture-only/`, paired with the
minimal, disabled [`akita-capture-only.dtsi`](akita-capture-only.dtsi). The
larger profile under `Google/akita/` matches the full-card candidate and does
not unmute either speaker amplifier.

The [offline mixer comparison](comparison/) found one active microphone
selector on a Husky build that the Akita build left disabled. It affects
six presets. The labels do not establish the physical microphone count.

See [READINESS.md](READINESS.md) for the AoC, firmware, probe, and speaker
safety gates, plus a read-only ALSA topology inspector.

The [offline capture check](capture/README.md) reproduces a PCM numbering
failure in PR #313 and tests a patch for the two-link card. Unpatched EP1
capture would open as PCM 0 and fail the driver's PCM 8 check. The patch
was compiled in scratch only. The normal build does not include this card
or the patch.

The profile is adapted from Omamobile's MIT-licensed `omamobile-audio` Pixel 8
Pro UCM. The Akita factory vendor XML describes two built-in microphones
(bottom and back) and the matching ALSA mic-ID list selects two entries and
disables two unused slots. Both profiles now use that source-matched list.
The Linux signal path and channel-to-hole capture results remain untested.

## Required platform pieces

The UCM file cannot create an audio card. A working native path still needs:

1. For the minimal capture-only card: a kernel containing the AoC/GSA and
   mailbox stack, AoC System MMU, `aoc` core, `aoc_alsa` card/PCM drivers, and
   the EP1/internal-mic DT links. This candidate has no CS35L41 nodes or
   playback links. The full card under `out/akita-sound.dtsi` also contains
   speaker links to both CS35L41 codecs, so its probe can depend on the amp
   nodes and SPI driver even while userspace chooses capture only. All
   candidate hardware nodes remain disabled in the shared tree.
2. The AoC firmware start chain through GSA and Trusty, using firmware from
   the owner's matching factory image. The vendor listing contains
   `aoc.bin`. Its install path and board-ID compatibility on Akita remain
   unconfirmed. PR #313's
   current rework is build tested; its reported audio boot is an earlier
   Pixel 8 Pro tree.
3. Linux `alsa-ucm-conf` and `alsa-utils` (`alsaucm`/`amixer`). PipeWire and
   WirePlumber are needed for a desktop VoIP application to discover and use
   this capture device. Use a recent UCM2 parser that supports `Syntax 6`.
4. A matching device-side AoC firmware startup unit plus ALSA UCM2. For the
   existing full-card UCM profile, Omamobile's microphone-only audio service
   loads both CS35L41 codecs and keeps both amps muted; it does not load
   speaker protection firmware or unmute them. Use the minimal capture-only
   UCM profile with the minimal DT candidate to avoid this amp dependency
   during first microphone-path bring-up. No service is enabled by this
   repository.

An ordinary Wi-Fi VoIP call using the phone's internal speakers also needs a
separate output profile and amplifier bring-up. Do not add or enable that path
until the speaker protection firmware, Akita-specific tuning/calibration,
channel-to-speaker mapping and kernel volume ceilings are verified on hardware.
For initial capture checks, keep playback disabled. The Akita device tree is
peripheral-only, so a USB headset or DAC is not currently available to the
phone; see [USB-FALLBACK](USB-FALLBACK.md) for the conditions required before
that route can be used.

The [USB full-duplex fallback](USB-FALLBACK.md) uses class-compliant USB audio
and the standard `snd-usb-audio` path. Akita is currently described as a USB-C
peripheral, so this is not reachable from a directly attached headset until a
verified host/OTG role is available.

## UCM install paths

For the first capture-only target, install
`ucm2/conf.d/aoc-snd-card/google,akita-aoc-capture-snd-card.conf` under
`/usr/share/alsa/ucm2/conf.d/aoc-snd-card/` and
`ucm2/Google/akita-capture-only/HiFi.conf` under
`/usr/share/alsa/ucm2/Google/akita-capture-only/`. This match is for the
candidate `model = "google,akita-aoc-capture-snd-card"`. This is the
expected ALSA long name. The separate sysfs ID is predicted to be
`googleakitaaocc` unless overridden or changed by a naming collision.

Install `ucm2/conf.d/aoc-snd-card/google,akita-aoc-snd-card.conf` under
`/usr/share/alsa/ucm2/conf.d/aoc-snd-card/` and `ucm2/Google/akita/HiFi.conf`
under `/usr/share/alsa/ucm2/Google/akita/`. The card's long name must be
`google,akita-aoc-snd-card`, matching the candidate DTS model. Confirm with
`aplay -l`/`arecord -l`, `alsaucm -c <card> list _verbs`, and `alsaucm -c
<card> list _devices`. Use a consenting local voice recording and inspect the
captured channels; do not test with a live call until capture, mute and route
behavior are understood.

## License and attribution

These UCM files are MIT licensed, following the upstream UCM profile. They are
adapted from `omamobile/omamobile`, `packages/omamobile-audio/ucm2/Google/husky/HiFi.conf`
and `packages/omamobile-audio/ucm2/conf.d/aoc-snd-card/google,husky-aoc-snd-card.conf`.

## Mock validation

On a Debian 13 ARM64 VM with `alsa-utils` and `alsa-ucm-conf` 1.2.14, I loaded
`snd-aloop` and ran `alsaucm` against a temporary copy of this profile. The
test copy changed the capture PCM lookup from Akita's `EP1 capture` link to
the loopback card's `Loopback PCM` name and commented out only the hardware
`cset` commands. `alsaucm` loaded the `HiFi` verb and listed the `Mic` device.
That checks UCM parsing and profile structure; it does not test Akita's route,
controls, microphone input or amplifier behavior.

ALSA's `null` PCM accepted one-second S16_LE/48 kHz mono streams in both
directions (`aplay` used `/dev/zero`; `arecord` discarded its generated zero
samples to `/dev/null`). Nothing was sent to physical speakers or captured
from a microphone. The temporary `snd-aloop` module was unloaded after testing.
