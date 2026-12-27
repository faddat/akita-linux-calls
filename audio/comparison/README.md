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

The platform group indices do not establish a physical mapping for
the mixer IDs. Husky's selector 2 remains unlocated. Neither the mode
label nor the TDM width establishes the microphone count or EP1 PCM
channel count. The [Akita capture candidate](../ucm2/Google/akita-capture-only/HiFi.conf)
requests two channels at 48 kHz on EP1. Keep those parameters provisional
and qualify Husky independently. XML route names cannot verify Linux
controls, signal, telephony or speaker readiness. See the
[bring-up gates](../READINESS.md).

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
