# USB audio fallback for native Wi-Fi calls

This is the generic full-duplex fallback for a USB headset or USB-C audio
interface that exposes both playback and capture as USB Audio Class endpoints.
It uses Linux's `snd-usb-audio` driver. No Akita-specific UCM profile is
needed for the kernel PCM path.

The [Iroh LAN client](../iroh/HEADSET.md) uses direct ALSA. It requires one
explicitly selected host USB Audio card with duplex device 0, subdevice 0.
On answer it rechecks the attachment and opens `plughw:N,0,0` in each
direction. It never selects PipeWire defaults. The generic inspector below
can also count USB devices whose PCM numbers differ, so its result alone
does not qualify a device for Iroh.

## Akita reachability limit

The current Akita device tree describes USB-C in peripheral mode. A USB-C
headset or DAC dongle plugged directly into the phone therefore cannot be
assumed to enumerate as an audio host. This fallback becomes usable only after
a verified USB host/OTG role is available, with a suitable USB-C adapter or
powered hub if the headset needs power. Do not infer host support from the
`snd-usb-audio` driver being present.

The [UAC2 gadget study](usb-gadget/) keeps the phone in peripheral mode.
The Iroh headset backend rejects that phone-side virtual card.

## Kernel and power/role gates

The [RAM kernel config](../native/ram.config) contains
`CONFIG_SND_USB_AUDIO=m`, which builds the
standard USB Audio/MIDI ALSA driver. It also has `CONFIG_USB_DWC3_DUAL_ROLE=y`,
Type-C class and role-switch support, Type-C TCPM/TCPCI/MAXIM modules, gadget
and NCM support. The DWC3 choice is dual-role rather than host-only. Those
compile options do not establish that the Akita connector can become a host.
The Akita DTS still sets `dr_mode = "peripheral"` and
`maximum-speed = "high-speed"`; it enables the DWC3 and USB2 PHY nodes but
does not describe a `usb-role-switch` property, VBUS supply, or USB-C Type-C
controller. The Akita kernel notes identify the MAX77759 Type-C controller at
I2C address `0x25` as undescribed. No Akita host-headset or VBUS-source runtime
test has been done. The public Akita bring-up notes report the USB gadget and
SSH over NCM working; that is evidence for the peripheral maintenance path,
not the host path.

An [upstream Husky test](https://github.com/omamobile/omamobile/pull/282#issuecomment-7530914644)
enumerated a keyboard, storage and Ethernet using private kernel changes
for role switching, VBUS and the USB2 path. That test covered a Pixel 8
Pro and did not establish USB Audio streaming or Akita host support.

The remaining hardware work is larger than selecting `host` in a sysfs file:
the board needs a reviewed Type-C controller/role path and host-role DWC3
Device Tree, plus an electrically safe VBUS source with current limiting and
power-role policy. USB Type-C data role and power role are separate concepts;
a dual-role DWC3 Kconfig selection alone proves neither. In the current merged
RAM config, `CONFIG_MFD_MAX77759=m` and `CONFIG_TYPEC_TCPCI_MAXIM=m`, while
`CONFIG_CHARGER_MAX77759` is explicitly unset. The upstream Omamobile config
fragment can request the charger module, but the RAM config overrides it off.
The Akita DTS notes that the Type-C controller at I2C `0x25` is undescribed
and that `tcpci_maxim` plus other charger-related drivers must remain blocked
with this DT. Do not load those modules as a host-mode experiment. A
class-compliant headset must be powered, enumerate under a USB host root hub,
and expose both USB Audio capture and playback PCMs. A powered hub can change
the power budget but does not supply the phone's missing data-role/controller
integration.

Akita's reported maintenance topology uses the same connector as a USB
peripheral for NCM and SSH. Switching that one DWC3 port to host mode
disconnects the peripheral gadget, so USB NCM SSH is expected to drop at the
role transition. Do not attempt role changes over that sole session. Arrange
and verify another maintenance path first; this audio work does not establish
a fallback.

The staged RAM image includes `alsa-lib`, `alsa-utils`, Baresip's ALSA module,
and the `snd-usb-audio` kernel module. It does not include PipeWire or
WirePlumber. The current Baresip configuration names `alsa,default` for both
capture and playback, so it does not select an enumerated USB headset by
identity. Runtime audio remains unverified; a call must select the USB ALSA
source and sink explicitly after host mode exists.

## Passive host headset inspector

[`tools/usb_headset_readiness.py`](tools/usb_headset_readiness.py) reads only
sysfs topology and checks for an ALSA card whose physical USB device has a
USB Audio interface beneath an enumerated host root hub, plus capture and
playback PCM device nodes on that same USB device. It reads any exposed
USB-role or Type-C data-role value. It never opens a PCM, reads PCM samples or
mixer values, writes controls or roles, or prints USB IDs or sysfs paths. It
does not inspect PipeWire policy or a call application's selected devices.
“Ready” means both PCM nodes and USB host/audio topology are present; it does
not prove signal, full-duplex streaming, safe volume, or the app route.

Run on a booted target only after the host role is independently established:

```sh
python3 audio/tools/usb_headset_readiness.py
python3 audio/tools/usb_headset_readiness.py --json
```

Fixture-only tests run without devices or ALSA access:

```sh
python3 -m unittest audio.tests.test_usb_headset_readiness -v
```

## Public references

- [Linux USB Audio Kconfig](https://github.com/torvalds/linux/blob/master/sound/usb/Kconfig): `SND_USB_AUDIO` is the USB sound-device ALSA driver and selects PCM support.
- [Linux DWC3 Kconfig](https://github.com/torvalds/linux/blob/master/drivers/usb/dwc3/Kconfig): host, gadget and dual-role are distinct controller build choices.
- [Linux USB Type-C connector class](https://docs.kernel.org/driver-api/usb/typec.html): describes registered port and role reporting/control.
- [USB Type-C Specification 2.0](https://www.usb.org/sites/default/files/USB%20Type-C%20Spec%20R2.0%20-%20August%202019.pdf): data and power roles, Type-C source behavior and VBUS requirements.
- [Omamobile Akita notes](https://github.com/omamobile/omamobile/blob/main/device/akita/NOTES.md): published first-light report for the Akita NCM gadget and SSH path.

## Desktop applications that use PipeWire

This section applies to a separate desktop installation. Skip it for the
Iroh client and the current RAM image.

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
its UCM lookup may report “UCM is not supported for this USB device.” The
passive inspector above confirms endpoint presence only; it does not establish
supported sample rates, channel counts, or formats. A later format check may
open a PCM and belongs in a separately opted-in test plan.

## No-stream validation

The passive inspector is the no-stream validation. Listing ALSA cards does not
record or play audio. A hardware-parameter query may open a PCM; a real capture
check or audible playback test also requires deliberate opt-in and a consenting
local test. None of those PCM operations is part of this readiness check.
