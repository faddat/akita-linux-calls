# Akita audio readiness gates

This inventory separates the native AoC microphone path from speaker output.
Nothing here enables an audio node, opens a PCM, changes an ALSA control, or
publishes firmware/calibration data.

## Capture-only candidate

[`akita-capture-only.dtsi`](akita-capture-only.dtsi) is a compile-only board
overlay. It describes the AoC EP1 capture frontend and `INTERNAL_MIC_TX`
backend only. The AoC, PMIC child, and sound-card nodes all remain disabled.
It contains no CS35L41 nodes, playback frontends, or TDM speaker links. The
candidate carries the zuma board ID/revision used in the local board overlay
and sensor rail references required by the PR #313 zuma AoC binding; those
values and dependencies still need an Akita source review before any enable.
PR #313's tested zuma path switches on S2MPG15 LDO7S (1.8 V) and LDO5S
(3.3 V) for AoC sensor supplies at probe. The candidate describes these
rails but leaves their PMIC child and the AoC disabled. Verify the Akita PMIC
mapping and rail ownership before enabling them; they are AoC sensor supplies,
not the microphone or speaker power rails.

The [offline capture test](capture/README.md) compiles this candidate
separately. The root build still uses the full card. The two minimal links
match the stock DAI IDs, and the test verifies 11 disabled nodes and 48
mailbox channels. The upstream binding rejects the Akita compatible pair.
The local draft binding accepts it.

**Unmodified PR #313 would reject the minimal card's EP1 open.** The
two-link topology assigns EP1 capture PCM 0, but the driver requires PCM 8.
The [test-only patch](capture/akita-ep1-pcm.patch) assigns the required
number without adding playback. The patched machine driver compiled and
linked as an AArch64 module in private scratch. A userspace test of the
driver's number check rejected 0 and 9 and accepted 8. No module was
installed or loaded. The pinned build still requires 32 AoC services to
reach its online state, including output control even on this minimal card.

The local Omamobile config fragment already enables the compile modules for
Trusty, GSA, AoC System MMU, AoC boot/rails/mailboxes/core/character device,
and AoC ALSA; the base arm64 config supplies ALSA PCM. `CONFIG_SND_SOC_CS35L41_SPI=m`
is present in that fragment for the full sound card but is not required by
this minimal overlay, which has no amp codec links. Kconfig presence alone
does not start the firmware or enable any DT node.

Capture still needs a matching Akita AoC boot chain: the GSA/Trusty path, AoC
System MMU, all required mailboxes, AoC core and ALSA drivers, correct board
identity, and the firmware startup service. PR #313's reported EP1 recording
was on a Pixel 8 Pro and an earlier tested tree; it is not an Akita result.
Other EP capture links in the full card include in-call, hotword, and AEC
routes that the PR says need additional configuration. EP1 is the only
candidate exposed here. The factory XML confirms two microphone entries and
the stock capture selector values; the AoC channel-to-hole result, Linux
signal, and actual controls remain untested.

Omamobile's Husky startup helper loads an installed file named `aoc.bin` from
`/usr/lib/firmware/updates/` or `/usr/lib/firmware/` after starting Trusty,
GSA, the System MMU, mailboxes and AoC core. That is the upstream loader's
installed name. The factory listing below confirms the Akita filename.
Firmware compatibility, the Akita device package and the startup service
still need review before this chain can be enabled.

The UCM capture-only candidate under `ucm2/Google/akita-capture-only/` sets
the source-matched two-mic ID list, mic DC blocker, mic record gain and EP1
mixer route. It has no playback device and does not touch amplifier controls.
The profile parsed in Debian ALSA UCM 1.2.14 using a temporary test copy with
the PCM name matched to the virtual Loopback PCM and `cset` lines removed.
The parser listed the `Mic` device; no PCM stream or ALSA control write was
performed. Its real hardware controls remain unobserved.

The current Omamobile microphone service is for the full sound card: it loads
both CS35L41 codec drivers, keeps their outputs muted, and does not load
speaker DSP firmware. It is not a dependency of this amp-free capture overlay
and should not be applied to it without a matching service/profile review.

The UCM path does not provide an independent mic route if the AoC/ASoC card
fails to probe. The full sound-card description in `out/akita-sound.dtsi`
connects the speaker TDM links to both CS35L41 codecs, so enabling that full
card can make the amplifier driver and SPI description part of card probe
even when userspace selects capture only. The minimal capture overlay avoids
that coupling for the first kernel bring-up. Keep both amplifier nodes
disabled for this stage.

## Owner factory vendor metadata

Read-only listing of `vendor.img` from the owner-provided Akita factory image
`akita-cp4a.261205.008.b2` confirmed these firmware filenames under
`vendor/firmware/`:

- AoC: `aoc.bin`.
- CS35L41 protection: `cs35l41-dsp1-spk-prot.wmfw`,
  `cs35l41-dsp1-spk-prot.bin`, and `R-cs35l41-dsp1-spk-prot.bin`.
- CS35L41 speaker calibration DSP set: `cs35l41-dsp1-spk-cali.wmfw`,
  `cs35l41-dsp1-spk-cali.bin`, and `R-cs35l41-dsp1-spk-cali.bin`.
- CS35L41 diagnostic DSP set: `cs35l41-dsp1-spk-diag.wmfw`,
  `cs35l41-dsp1-spk-diag.bin`, and `R-cs35l41-dsp1-spk-diag.bin`.

These are filenames only. The vendor partition was listed in private scratch;
only the named XML configuration files were extracted there for metadata
review. No audio firmware blob was opened, copied into the shared tree, or
published. The factory ZIP does not contain a `persist` partition, so the
per-phone amplifier calibration settings were not available here.

The same vendor image includes `etc/audio_platform_configuration.xml`,
`etc/mixer_paths.xml`, `etc/mixer_paths_aidl.xml`, and
`etc/mixer_paths_ti.xml`; the first three were privately inspected as XML
metadata. The platform file declares one `speaker` device using `cs35l41`,
with two speakers and acoustic-shock protection. Mixer metadata names the two
amplifier control groups `AMP` and `R AMP`; it does not establish which is top
or bottom. The initial controls keep both amp-enable switches off, and the
speaker route selects the Protection DSP on both channels. Do not copy its
speaker gain settings into Linux before the Akita hardware and calibration
gates below pass.

The platform file declares two built-in microphones: a bottom microphone and
a rear-facing microphone. The stock capture routes set the mic-ID list to two
active entries and two disabled entries; the UCM candidate follows that
shape. The source routes `audio-recordC` through `EP1 TX Mixer
INTERNAL_MIC_TX`. This confirms a two-mic metadata/route expectation in the
matching factory image, but does not prove Linux capture or identify which
AoC channel corresponds to which opening.

## Speaker path

The current full overlay is still a disabled source candidate, not a safe
speaker configuration. Its CS35L41 nodes do not yet establish Akita-specific
VA/VP supply references, protection tuning, calibration loading, or volume
limits.
It must not be enabled for speaker playback on the strength of the capture
profile or a visible ALSA playback PCM.

Before enabling either speaker, require all of these gates:

1. Confirm the two Akita CS35L41 identities, SPI chip-select/reset/interrupt
   wiring, supply rails, and top/bottom mapping from a reviewed,
   owner-authorized hardware record. The factory audio XML confirms a two-amp
   speaker path but does not map its `AMP`/`R AMP` groups to top/bottom. The
   lower amp's GPIO chip-select path also needs the PR #313 s3c64xx native-CS
   fix.
2. The owner vendor image filenames are inventoried above. Derive each
   driver's request path from the final DT/driver and verify its top/bottom
   firmware association before any load. Do not copy or publish firmware
   binaries.
3. Confirm that the protection firmware loads for each amp and that the
   per-phone factory calibration is applied to the correct amp and read back
   through the supported calibration interface. Keep all calibration values
   private. PR #313 reports that its Husky bottom speaker stayed silent until
   factory calibration was applied; this is a safety and function gate for
   Akita, not proof that Akita uses an identical file or layout.
4. Establish a muted boot state, working protection DSP on both channels, and
   conservative hardware/software gain ceilings before making any audible
   output test. No speaker UCM device belongs in the capture-only profile.

The owner factory ZIP's outer package listing also includes `gsa.img` and
`gsa_bl1.img`; their contents were not inspected. The AoC boot helper's
upstream installed path remains `/usr/lib/firmware/updates/aoc.bin` or
`/usr/lib/firmware/aoc.bin`. The exact per-phone calibration input and any
Akita-specific install-path override remain unconfirmed. No firmware bytes or
calibration values were read.

## Read-only ALSA endpoint inspector

[`tools/alsa_readiness.py`](tools/alsa_readiness.py) checks only whether the
expected capture-only ALSA card ID, its sysfs capture/playback PCM entries,
and matching `/dev/snd/controlC*` node exist. It does not use `amixer`,
`alsaucm`, `arecord`, or `aplay`; it never opens PCM/control devices and never
prints card IDs or device metadata. The expected sysfs ID is
`googleakitaaocc`. In the pinned kernel, `sound/core/init.c` derives
the ID by taking alphanumeric characters from the card's short name, up
to 15 characters. UCM instead uses the long name
`google,akita-aoc-capture-snd-card`. The sysfs ID is a prediction. For
collisions or overrides, pass the reviewed ID with `--card-id`.
The tool still suppresses the value from its output.

`capture_endpoint_present` reports any matching capture PCM and control
node. `expected_capture_pcm8_present` requires a capture PCM numbered 8
and a control node for that same card. A PCM 0 entry alone cannot pass
the second check. Neither result identifies the actual stream or opens it.

On a booted Linux system, run:

```sh
python3 audio/tools/alsa_readiness.py
```

Fixtures can be checked without a device:

```sh
python3 -m unittest discover -s audio/tests -v
```

An endpoint-present result establishes sysfs/dev-node topology only. It does
not establish firmware startup, mic signal, speaker protection, calibration,
safe gain, or call quality. The speaker safety gate is always reported as
unchecked.

## Public references

- [linux-omamobile PR #313](https://github.com/omamobile/linux-omamobile/pull/313):
  zuma AoC and CS35L41 dependencies, EP1 capture report, amplifier protection
  and factory calibration notes.
- [Omamobile Pixel 8a device status](https://omamobile.org/devices/akita/):
  the Akita speakers/mics remain an unvalidated device capability.
- [Omamobile audio package](https://github.com/omamobile/omamobile/tree/main/packages/omamobile-audio):
  source of the provisional capture-only UCM structure.
