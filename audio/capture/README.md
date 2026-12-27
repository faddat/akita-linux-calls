# Akita EP1 offline check

The disabled [two-link card](../akita-capture-only.dtsi) **would fail the
PCM open check in unmodified PR #313**. The separate
[patch](akita-ep1-pcm.patch) fixes the device number in a disposable test
build. Neither this patch nor the minimal card is included by
[`build.py`](../../build.py), which generates the full 54-link study.
The normal Akita board DTB and physical devices are unchanged.

## Why PCM 8

| Stage | Evidence from the pinned sources |
| --- | --- |
| DT | EP1 capture is `0x40000000`. The internal mic backend is `0xc000000a`. Both match all four local Akita stock trees. |
| [Machine driver](https://github.com/Somnius/linux-omarchy-mobile/blob/ed41cf3c896aed3b8a1cc0d202b944318d56d02f/drivers/soc/google/aoc/alsa/aoc_alsa_card.c) | The table ranks `audio_capture0` eighth counting from zero. The sorter compacts the links it actually receives. Without the eight playback entries the FE comes first. The BE uses `no_pcm`. |
| [ASoC](https://github.com/Somnius/linux-omarchy-mobile/blob/ed41cf3c896aed3b8a1cc0d202b944318d56d02f/sound/soc/soc-core.c) | `card->num_rtd` starts at zero. Runtime allocation increments it once per link. `soc_init_pcm_runtime()` runs link init before `soc_new_pcm()`. |
| [PCM open](https://github.com/Somnius/linux-omarchy-mobile/blob/ed41cf3c896aed3b8a1cc0d202b944318d56d02f/drivers/soc/google/aoc/alsa/aoc_alsa_pcm.c) | `snd_aoc_pcm_open()` requires EP1 capture to be device `UC_AUDIO_RECORD` (8). It returns `-EINVAL` for PCM 0. UCM's dynamic device lookup cannot change this. |

After sorting, the patch installs a link-init callback only for the Akita
compatible with exactly these two ports and both dummy codecs. The callback
sets the FE runtime ID to `UC_AUDIO_RECORD`. It leaves the DAI IDs, PCM
open guard, backend, service checks, and full card untouched. Dynamic ALSA
minors are required in this build. No playback links are added.

## Reproduce

Run from the repository root with the local [pinned references](../../fetch.py),
Python 3, clang and dtc. The checker builds a temporary DTB with the minimal
card alone, verifies all 11 disabled nodes, AoC dependencies and 48 mailbox
channels, then compares route names, mixer settings and UCM selection against
the expected two-channel 48 kHz profile. Stock metadata comparisons skip
when the private stock DTBs are absent.

```sh
python3 -B -m audio.capture.contract
python3 -B -m unittest discover -s audio/tests -v
```

The upstream sound schema rejects the Akita compatible pair, although the
driver matches the zuma fallback. The project's existing
[draft binding](../../out/akita-binding.patch) accepts this disabled card.
After the project's [schema setup](../../validate.py), run the optional check
below. Disabled nodes can suppress required-property errors in dt-schema,
so the Python checks verify the model, links and providers independently.

```sh
PATH="$PWD/.venv/bin:$PATH" python3 -B -m audio.capture.contract --schema out/schemas
```

For the full check, use the private Linux source at
`03014b76eb5179e5058bca601d03c3125556d1b6` with all 29 patches of
[PR #313](https://github.com/omamobile/linux-omamobile/pull/313) through
`ed41cf3c896aed3b8a1cc0d202b944318d56d02f` applied. The patch series
SHA-256 is `bff4cc9ae6a313c4c90a6edfbd92431b6c48d8abd2291441314c32f5a243abff`.
Use the matching completed LLVM arm64 [kernel build](../../kernel/README.md)
including generated headers and `Module.symvers`. The recorded check used
the combined #313 and #330 tree with clang 19. The script verifies
[12 input hashes](kernel-inputs.sha256), checks the generated configuration,
and patches only a temporary copy of the card driver.

```sh
audio/capture/check-module.sh "$KERNEL_SRC" "$OUT"
```

The [userspace harness](probe.c) compiles the original sorter, service table,
number guard and patched callback with minimal kernel stand-ins. It reproduced
the PCM 0 failure, accepted 8, rejected 9, and checked exclusion of other
boards, ports, link counts and external codecs. Kbuild separately produced
an AArch64 `aoc_alsa_dev.ko` including the callback, passed modpost and
reported dependencies on `aoc_alsa_dev_util`, `snd-soc-core` and `snd-pcm`.
Scratch files are removed on exit. Nothing is installed, loaded or recorded.

## Remaining runtime dependencies

The [service driver](https://github.com/Somnius/linux-omarchy-mobile/blob/ed41cf3c896aed3b8a1cc0d202b944318d56d02f/drivers/soc/google/aoc/alsa/aoc_alsa_drv.c)
waits for the full service count before marking audio online. This build's
ALSA Makefile defines `CONFIG_SOC_GS201=1` and its kernel configuration
leaves `CONFIG_SOC_ZUMA` unset. That selects 32 service names including
playback and hotword services. The card checks `audio_output_control`
even for capture. The input controls and EP1 stream also require
`audio_input_control` and `audio_capture0`. Service availability on Akita
is unknown. The patch does not relax these prerequisites.

The [existing readiness gates](../READINESS.md) still apply. A build cannot
establish service enumeration, hardware routing, microphone gain safety,
the mic channel map, or call audio. The UCM control values are checked as
text only. No ALSA control, PCM, firmware or speaker was accessed.
