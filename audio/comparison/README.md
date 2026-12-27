# Pixel 8 Pro and Pixel 8a microphone routes

**Keep Akita's capture selector out of a Husky UCM profile.** In the
reviewed Pixel 8 Pro snapshot it would disable the third active selector.
These observations compare an August Husky configuration with a December
Akita configuration. The build months differ, so the comparison cannot
isolate a hardware difference from a software change.

| XML observation | Pixel 8 Pro (Husky) | Pixel 8a (Akita) |
| --- | --- | --- |
| Main-body microphone addresses in group 0 | 0 bottom, 1 back | 0 bottom, 1 back |
| Startup mic-ID slots | `-1,-1,-1,-1` | `-1,-1,-1,-1` |
| Active mic-ID list, in slot order | `0,1,2,-1` | `0,1,-1,-1` |
| Initial TDM 0 RX and TX channel counts | 4 each | 4 each |
| Primary recording / VoIP / call uplink | EP1 / VOIP / EP4 | EP1 / VOIP / EP4 |
| Call downlink to speaker or earpiece | EP5 to TDM 0 RX | EP5 to TDM 0 RX |

The one selector difference appears in six presets. Both `microphones`
and `back-microphones` inherit it for normal recording, `VOICE` and
`VOICE_COMMUNICATION,VOICE`. Both snapshots change the mic recording
soft gain between normal and voice modes. Their separate GSENet VoIP
routes both use the `3MIC` mode label, even on Akita.

## What was tested on Husky

The XML alone does not locate selector 2. A separate
[Husky tap test in Omamobile #1110](https://github.com/omamobile/omamobile/pull/1110)
identified 0 at the bottom, 2 at the top and 1 at the rear on the tested
phone. The [Husky Linux UCM](https://github.com/omamobile/omamobile/blob/main/packages/omamobile-audio/ucm2/Google/husky/HiFi.conf)
selects `0,2,1,-1` and requests **two** EP1 channels at 48 kHz. Its order
differs from the Android snapshot. The number of active selectors, PCM
channel count, TDM width and `3MIC` mode label describe different things.

The [Akita candidate](../ucm2/Google/akita-capture-only/HiFi.conf) requests
two channels at 48 kHz with `0,1,-1,-1`. Akita still needs its own physical
mapping and Linux signal check. The EP4/EP5 entries describe telephony
routes in Android XML. They do not supply an Iroh call audio path.
See the [bring-up gates](../READINESS.md).

## Reproduce offline

Set `PROFILES` to a private directory outside this checkout. Under it,
place `audio_platform_configuration.xml` and `mixer_paths_aidl.xml`
from each matching build in its own `husky` or `akita` subdirectory.
The labels come from those directory names. Check the source assignments
before running the commands from the repository root.

```sh
python3 -B audio/comparison/compare.py "$PROFILES"
python3 -B -m unittest audio.tests.test_comparison -v
```

The tool reads only those four XML files, resolves mixer path references
in order and indexes selector writes by slot. The JSON compares the
selected fields and route checks only. It omits raw XML, microphone
identifiers, gain values and input paths. No XIncludes are loaded and
no hardware, UCM or mixer state is accessed. Tests generate their own
temporary examples.
