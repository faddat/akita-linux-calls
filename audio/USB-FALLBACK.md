# USB audio fallback for native Wi-Fi calls

This is the generic full-duplex fallback for a USB headset or USB-C audio
interface that exposes both playback and capture as USB Audio Class endpoints.
It uses Linux's `snd-usb-audio` driver and the distro's ALSA/PipeWire device
discovery. No Akita-specific UCM profile is needed for the kernel PCM path.

## Akita reachability limit

The current Akita device tree describes USB-C in peripheral mode. A USB-C
headset or DAC dongle plugged directly into the phone therefore cannot be
assumed to enumerate as an audio host. This fallback becomes usable only after
a verified USB host/OTG role is available, with a suitable USB-C adapter or
powered hub if the headset needs power. Do not infer host support from the
`snd-usb-audio` driver being present.

Without USB host mode, the UCM profile in this directory remains capture-only;
there is no safe built-in speaker output path yet. A USB audio gadget that
exports the phone as a peripheral to a separate host is a different topology
and is outside this fallback.

## Select a full-duplex headset explicitly

Install the normal distro packages for `alsa-utils`, `alsa-ucm-conf`, PipeWire,
and WirePlumber. Connect a class-compliant headset only after host mode is
verified. Then inspect devices without opening a stream:

```sh
aplay -l
arecord -l
wpctl status
```

Choose the USB playback sink and USB capture source by their displayed names.
In the desktop audio settings, set both defaults to that same USB device, or
use its entries from `wpctl status`:

```sh
wpctl set-default SINK_ID
wpctl set-default SOURCE_ID
```

Those commands only change PipeWire defaults; they do not start playback or
capture. Applications must still explicitly open the selected source and sink.
Do this with calling applications stopped if changing the capture default must
not alter an active app's source. For a call, verify the app's device chooser
shows both USB input and USB output before connecting.

`alsa-ucm-conf`'s `USB-Audio` profile covers a set of known USB IDs. An
unlisted class-compliant device can still expose ALSA playback/capture PCMs;
its UCM lookup may report “UCM is not supported for this USB device.” In that
case use PipeWire's ALSA device nodes or the device's direct ALSA PCM names,
and set channels/rate from `arecord -D hw:CARD,DEV --dump-hw-params` and
`aplay -D hw:CARD,DEV --dump-hw-params`. Do not guess a device's capture channel
count or sample format.

## No-stream validation

Listing cards and hardware parameters is safe. The examples here do not record
or play audio. A real capture check or audible playback test requires deliberate
opt-in and a consenting local test; neither is part of profile validation.
