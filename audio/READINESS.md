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

The Omamobile build fragment includes the Trusty, GSA, AoC and ALSA
drivers. Its `CONFIG_SND_SOC_CS35L41_SPI=m` is for the full sound card.
The minimal overlay has no amp codec links. **The separate
[RAM configuration](../native/ram.config) excludes Trusty, GSA and UFS.**
That build lacks the internal audio boot chain and storage access to
per-phone calibration.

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

Husky's full-card startup uses both CS35L41 codecs. Speaker calibration
has a separate service. Neither service is suitable for this amp-free
Akita capture overlay.

The UCM path does not provide an independent mic route if the AoC/ASoC card
fails to probe. The full sound-card description in `out/akita-sound.dtsi`
connects the speaker TDM links to both CS35L41 codecs, so enabling that full
card can make the amplifier driver and SPI description part of card probe
even when userspace selects capture only. The minimal capture overlay avoids
that coupling for the first kernel bring-up. Keep both amplifier nodes
disabled for this stage.

## What upstream tested on Husky

* [Kernel PR #313](https://github.com/omamobile/linux-omamobile/pull/313)
  reports **94 total AoC services** and EP1 recording on the Pixel 8 Pro
  running [12ca2feed](https://github.com/Somnius/linux-omarchy-mobile/tree/husky-aoc-tested-12ca2feed)
  with an extra sound-card overlay. The
  [December 17 rework](https://github.com/omamobile/linux-omamobile/pull/313#issuecomment-7795592556)
  at this project's pin is build-tested only. The
  [card node was still outstanding](https://github.com/omamobile/linux-omamobile/pull/313#issuecomment-7808773428).
* [The microphone test](https://github.com/omamobile/omamobile/pull/1110)
  identified bottom, top and rear IDs on the tested Husky. See the
  [selector comparison](comparison/) before interpreting the two-channel
  UCM profile.
* [The Husky AoC notes](https://github.com/omamobile/omamobile/blob/main/device/husky/AOC-PLAN.md#L57-L65)
  distinguish EP1 **capture** from EP1 **playback**, which stalled the AoC.
  The reported media path used EP6 deep-buffer playback. The
  [pinned machine driver](https://github.com/Somnius/linux-omarchy-mobile/blob/ed41cf3c896aed3b8a1cc0d202b944318d56d02f/drivers/soc/google/aoc/alsa/aoc_alsa_card.c#L2035-L2049)
  selects that playback workaround for the Husky compatible only.
* [Husky calibration](https://github.com/omamobile/omamobile/pull/1128)
  used per-phone records. [PR #1485](https://github.com/omamobile/omamobile/pull/1485)
  reports protection firmware load failures on three of six boots.
  Its retry passed mock tests, with recovery on hardware still unconfirmed.
  [Draft #1478](https://github.com/omamobile/omamobile/pull/1478) reports
  a silent earpiece and an unverified DSP bypass. Keep both playback
  paths out of the Akita capture experiment.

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

## Passive capture layout check

[`tools/capture_readiness.py`](tools/capture_readiness.py) requires an
explicit root. Test with the synthetic fixtures first. An existing trusted
Linux tree must preserve `sys`, `proc`, sysfs links and character-device
metadata under `dev/snd`. An ordinary copy of file contents is insufficient.

```sh
python3 -B -m unittest audio.tests.test_capture_readiness -v
python3 -B audio/tools/capture_readiness.py --root "$SNAPSHOT"
```

The script reads only device tree, sysfs and procfs metadata. It checks
device numbers with `lstat`, never opens a sound node, and prints no paths,
raw counters, IDs or firmware details. Exit 1 reports the first missing or
inconsistent stage as `blocked_at`. The disabled two-link test DT stops at
`device_tree_enabled`. A normal tree without the minimal card stops earlier.

Exit 0 means `capture_layout_observed` for this pin only. It requires all
of the following.

1. The Akita board identity, exact two-link capture card, correct AoC
   phandles and 48 mailbox channels. The full card must be absent and
   the known speaker SPI controller must be disabled and have no children.
2. Enabled capture dependencies, a matching AoC platform binding and
   zero [restart and coredump counters](https://github.com/Somnius/linux-omarchy-mobile/blob/ed41cf3c896aed3b8a1cc0d202b944318d56d02f/drivers/soc/google/aoc/aoc.c#L882-L898)
   before and after inventory.
3. All [32 services required by this ALSA build](capture/README.md#remaining-runtime-dependencies)
   bound to `aoc_alsa` under that AoC. This is a subset of the overall
   service inventory. The tool checks [individual service devices](https://github.com/Somnius/linux-omarchy-mobile/blob/ed41cf3c896aed3b8a1cc0d202b944318d56d02f/drivers/soc/google/aoc/aoc.c#L1401-L1428)
   because the [summary attribute](https://github.com/Somnius/linux-omarchy-mobile/blob/ed41cf3c896aed3b8a1cc0d202b944318d56d02f/drivers/soc/google/aoc/aoc.c#L983-L1025)
   is limited to one page.
4. Exactly one `googleakitaaocc` with the expected DT and machine driver,
   a control node, and PCM 8 capture as its sole user PCM. Matching
   `/proc/asound/cardN/pcm8c/info` must report `CAPTURE` and the
   [dynamic ASoC stream ID](https://github.com/Somnius/linux-omarchy-mobile/blob/ed41cf3c896aed3b8a1cc0d202b944318d56d02f/sound/soc/soc-pcm.c#L3009-L3024)
   `EP1 capture (*)`. This requires ALSA procfs support.

The result describes one observation. It cannot establish stability,
firmware compatibility, UCM controls, microphone signal, privacy controls
or speaker safety. No automatic firmware startup or audio test follows it.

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
