# USB headset audio on Linux

Use the LAN launcher's required `--card N` argument to select **one known
USB headset** by its current ALSA card index (0–31). Confirm the intended
peer and headset in the terminal. Audio starts only after the call is
answered. The separate [virtual lab](AUDIO.md) keeps using `snd-aloop`.

Use an existing Linux USB host with a class-compliant headset, the
`snd-usb-audio` driver, read access to sysfs and permission to open both
ALSA PCM nodes. The client needs Python 3.9 or newer, `ctypes`,
`libasound.so.2`, the ALSA plug plugin and `libopus.so.0`.

The selected hardware must support simultaneous capture and playback on
device 0, subdevice 0. A USB speakerphone or a DAC with amplified speakers
can also advertise duplex audio. **Verify the actual headset and listening
level yourself.** The checks cannot determine what is plugged into an
analog jack. This client never selects an alternate card, a built-in
speaker, a default route or a mixer setting. It has no volume control.

## How the route is checked

1. The launcher calls `headset_factory(card)`. This passively checks the
   selected card's USB Audio interface, driver, host root hub, data roles
   when exposed, and matching capture and playback character devices. It
   pins the observed USB attachment and device nodes in memory. An
   explicitly non-host role also blocks preflight on multiport machines.
2. On answer the factory's `HeadsetVoice` rechecks that identity and opens
   only `plughw:N,0,0` in both directions. ALSA can convert the headset
   format to and from the [8 kHz mono call format](AUDIO.md). Each handle
   must report the intended card, device, subdevice and direction. Both
   must be configured and pass the half-duplex check before capture starts
   or playback samples are written.
3. During a call the client checks the attachment every 250 ms in
   addition to handling ALSA errors. Losing either endpoint, a changed
   identity or a busy device ends audio in both directions. There is no
   automatic reconnection. After unplugging, recheck the card index and
   launch again to authorize the new attachment.

Mute leaves capture open, sends encoded silence and keeps incoming
playback active. Hangup drops both streams. The audio code saves no
samples or packet logs. Applications embedding the backend can use
`HeadsetVoice(on_packet, on_error, card=N)` directly for a single call,
which pins at start. Prefer the factory for an identity pinned across
calls. Both use the [Voice callback and shutdown contract](AUDIO.md).

## Akita host mode and NCM

The [Akita USB bring-up notes](../audio/USB-FALLBACK.md) describe a
peripheral-mode USB-C port for the NCM network gadget. A directly attached
USB headset requires the phone to act as a USB host. Switching the same
port to host mode would disconnect NCM and any SSH session using it.
Do not rely on that session for a role change. This client makes no
USB role, power, kernel module or network configuration changes. A
working Linux host route does not establish host support on Akita.

## Offline tests

From the repository root run these two commands.

```sh
python3 -B iroh/tests/test_headset.py -v
python3 -B iroh/tests/test_voice.py -v
```

The tests use synthetic sysfs trees, mocked PCM handles, generated
in-memory samples and real Opus. Linux also checks the software-only ALSA
`null` PCM, including its rejection as a headset. No physical headset,
microphone, speaker or network connection is required. These checks
cannot verify physical USB streaming, audio quality or hardware volume.
