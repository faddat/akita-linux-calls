# Manjaro Mobile · Akita Calls

This independent project brings together a Pixel 8a Linux boot experiment,
a Manjaro ARM desktop and peer-to-peer communication apps in one repository.

**[Manjaro Mobile Chat](iroh/chat/)** uses the same Iroh core on
[Manjaro](iroh/chat/linux/), [macOS and iOS](iroh/chat/apple/) and
[Android](iroh/chat/android/). Start sharing on a private network or choose
an [Internet relay](iroh/chat/#across-networks) on both devices. Exchange one
invite and compare the IDs before accepting. The [QR guide](iroh/chat/#use-a-qr-image)
shows how to pair a Manjaro screen with an iPhone or the optional
[Mac](iroh/chat/apple/#optional-mac-camera) and Android scanners.
Both peers must be online together.
[Build the core](iroh/chat/build/) or [read the app protocol](iroh/chat/API.md).

**[Try a direct connection across networks](iroh/chat/PEER.md)** with a
trusted person. Both people enable **Try a direct connection** under
**Internet relay**. After acceptance, Iroh can exchange local and public
IP addresses and try a direct route. The app shows which path is in use
and can continue over a relay when a direct path is unavailable. The
direct option and Internet test calls are separate, default-off choices.
[Reproduce a route change](iroh/chat/tests/peer_lab/vm/) with a private
relay and two test peers inside a diskless virtual machine. It can interrupt
direct traffic during a synthetic call without using the Internet.

**[Try a nearby chat without a router](iroh/chat/android/hotspot/)** using
the optional Android 13+ hotspot build. Join its Wi-Fi from another phone
or Mac, then exchange a separate Iroh invite. The Android host can scan
the invite on a Manjaro screen while remaining in chat. The app controls
and simulated Wi-Fi tests passed. A physical hotspot trial is still pending.

**[Try a call inside chat](iroh/chat/VOICE.md)** on a private network or
[test across networks](iroh/chat/VOICE.md#test-across-networks) with the
optional Voice Lab clients. Both people must opt in before starting a relay
session. The public relays are for development and testing.
Try the [silent preview](native/compact/#silent-call-preview) in two virtual
phones without granting microphone access. Both phones received synthetic
frames while exchanging text. Live audio on the Pixel, cellular data and
carrier calls remain unverified. The standard chat apps have no audio controls.

**[Test a Bluetooth headset in QEMU](audio/headset-lab/)** with no
physical radio or microphone. Two virtual controllers paired, carried
distinct tones through the hands-free profile and Iroh in both directions,
and released audio after a call and a return call. This Linux test does
not establish a [Bluetooth voice route on the Pixel](audio/BLUETOOTH.md).

**[Boot two compact phones](native/compact/)** to try chat with an on-screen
PIN, keyboard and a private network. Each phone boots its own embedded
Manjaro ARM root with no SSH server or external root transfer. You can
[check both phone screens](native/compact/#check-two-screens-automatically)
from first unlock through two-way delivery and a silent call. A separate
touch-only Pixel 8a build fits the five boot partitions and passed
[offline signing and early boot checks](native/compact/#check-the-locally-signed-package-on-a-virtual-board).
You can [rehearse the package with both stock recovery archives](recovery/#rehearse-a-compact-package-offline).
It still needs an on-device boot test.

**[Keep ten apps on the compact phone](native/compact/apps/)** with
`--built-in-apps`. Open Files, Notes, Calculator, Settings, Contacts,
Terminal, Clock, Sketch, Gallery and Guide without an app transfer.
The [compact Mac link](native/compact/apps/#pair-with-a-mac-without-an-app-pack)
also works with just the boot bundle. Files and chat identity disappear
on restart.

<p>
  <img src="docs/screens/tools-home.png" width="22%" alt="Manjaro Mobile with the built-in apps">
  <img src="docs/screens/tools-notes.png" width="22%" alt="Editing a checklist">
  <img src="docs/screens/tools-gallery.png" width="22%" alt="Gallery with the built-in landscape">
  <img src="docs/screens/tools-both.png" width="22%" alt="Compact tools alongside the optional full desktop">
</p>

**[Load the full app suite on a compact boot](native/compact/desk/)** from
a trusted host. The embedded Manjaro system can start on its own. A
separate 250 MB app pack adds the browser, utilities, dialers and media
apps in RAM. Two QEMU phones mounted the pack, exchanged chat messages
and tried silent calls. The signed 8a candidate passed offline checks.
The USB transfer on a physical 8a remains unverified.

**[Chat with a virtual Manjaro phone from a Mac](native/compact/desk/#mac-and-one-virtual-phone).**
Open Mobile Chat on both, show the phone’s QR and ask the launcher to
read it. The Mac can then connect over loopback. A separate automated
test uses the Swift bridge and the phone’s touchscreen UI to try chat,
mute and return calls with synthetic audio.

**[Test chat over simulated Wi-Fi](native/compact/wlan/sim/)** with two
software radios and the compact Manjaro filesystem. The station joined a
private WPA2 network, got a DHCP lease, resolved a local name and exchanged
Iroh messages in both directions. A separate [Android Runtime test](native/compact/wlan/sim/#android-apk-and-manjaro)
replaced the second Linux client with the Java bridge and native library
from the Android APK. The physical Pixel radio still needs an association test.

**[Try Manjaro Mobile in QEMU](native/apps/)** with a browser, files,
terminal, settings, calculator, notes, messaging, contacts, maps, dialers,
camera, photo viewer, music and video. Open two phones on a private LAN
or [connect the Mac app to one virtual phone](native/apps/#mac-and-one-phone).
You can add [Call Preview to both desktops](native/apps/#silent-calls-on-two-desktops)
for one boot. Try the touchscreen controls or run the automatic call and chat test.

<p>
  <img src="docs/screens/mobile-home.png" width="23%" alt="Manjaro Mobile home screen and favorite apps">
  <img src="docs/screens/mobile-local.png" width="23%" alt="Choose a local network for a private chat">
  <img src="docs/screens/mobile-chat.png" width="23%" alt="English and Khmer messages acknowledged on the first virtual phone">
  <img src="docs/screens/mobile-reply.png" width="23%" alt="Replies on the other virtual phone">
</p>

The expanded app image and these screenshots are from virtual phones.
The camera, modem, radio and built-in audio still need hardware testing.
The [compact Wi-Fi panel](native/compact/wlan/) and the
[full desktop Wi-Fi helper](wifi/mobile/) are for a private Pixel lab.
This repository contains source, build recipes and tests. Keep generated
images, keys, invites and owner firmware private.

**A physical Pixel 8a booted an earlier Manjaro ARM image and ran Phosh.** The 8a and a Mac
completed an outgoing and a return Iroh call over USB networking. They
received all 2,000 synthetic Opus frames across the two calls. The phone
used a host to load that earlier root into RAM each boot. The built-in
microphone, speaker and carrier calls remain unavailable.

[Read the hardware results](docs/AKITA-HARDWARE.md) · [Repeat the USB call check](iroh/probe/) · [Try the touch controls](iroh/touch/)

[Try direct Iroh calling](iroh/) · [Build the Manjaro lab](native/) · [Compare Pixel builds](native/BOARDS.md) · [Review the boot limits](boot/) · [Check recovery](recovery/)

<p>
  <img src="docs/screens/iroh-ready.png" width="29%" alt="Peer-to-peer Opus call ready in the first guest">
  <img src="docs/screens/iroh-incoming.png" width="29%" alt="Answer or decline on the second guest">
  <img src="docs/screens/iroh-connected.png" width="29%" alt="Connected Iroh call with mute and timer">
</p>

The screenshots above show the two virtual phones. The separate [SIP dialer](dialer/) can also call through a [private exchange](native/PBX-BUILD.md)
or directly over TLS with DTLS-SRTP media. A [PIN session](native/SEAT.md) opens
the regular Phosh desktop. **This experimental build has no verified cellular data or emergency service. Keep another working phone. Do not rely on it for a hike.**

## Pixel builds

| Model | Offline checks and QEMU results |
| --- | --- |
| [Pixel 8a](native/) | Akita kernel, [display study](display/), packaged kernel and ramdisks, Iroh with Komodo |
| [Pixel 8 Pro](husky/kernel/) | Husky MP1.0 kernel, [August and December packages](husky/boot/), Iroh with Komodo stage 1 |
| [Pixel 9 Pro XL](komodo/kernel/) | Komodo baseline and [display and touch candidate](komodo/peripherals/), [both package layouts](komodo/boot/), Iroh with Akita and Husky |

[Reproduce the three builds](native/BOARDS.md). The guests boot from a
streamed root in RAM. The physical 8a used five images on slot B. Each model has a separate device tree and loader identity.

## Can a data plan carry a call?

A data plan can carry voice if the native system has a usable IP connection and can reach its peer. The Iroh dialer works over a private IP link. The SIP dialer needs a reachable peer or SIP server. No SIM data session has been established under Linux on this Pixel 8a. The guest network is isolated. A working Android data plan does not establish a Linux data path, and carrier voice needs additional modem, IMS and audio integration.

## What works

| Area | Verified | Still open |
| --- | --- | --- |
| [Manjaro ARM](rootfs/) | Built from a pinned base and signed packages. Two isolated guests run a diskless root and the [mobile dialer](dialer/). | Boot without the USB host and retain changes safely across restarts. |
| [Voice over IP](voip/) | [Direct Iroh over QUIC](iroh/) with Opus. Direct and registered calls, return calls, decline and microphone mute. G.711 and low-data Opus passed two-way speech checks. The direct test pair also passed SIP over TLS with DTLS-SRTP audio. The [guest lab](native/) also returns an echo. | A real microphone, earpiece or headset, sleep and wake, and a maintained network connection. |
| [Boot chain](boot/) | Built a Linux Image, modules and the Akita DTB. The [extracted kernel and three ramdisks](native/HANDOFF.md) reached Manjaro in QEMU without a console. The unlocked 8a ran Linux from B and later reported a completed Android boot on A. | The [slot transition](docs/AKITA-SLOT-LIFECYCLE.md) was not observed. Repeated autonomous Linux boots remain unverified. |
| [Display](display/) and [Wi-Fi](wifi/) | The 8a enabled a 1080 × 2400 DSI output, registered Goodix touch, served the USB link and initialized a blocked BCM4383 interface. | Wi-Fi association, reconnection and reliable sleep and wake. |
| [Audio](audio/) and [modem](cellular/) | Mapped the two built-in mics and compiled an [EP1 capture fix](audio/capture/) separately. Linked a separate [display, audio and modem kernel](kernel/) with audio and modem board candidates disabled. [Modem userspace tests](cellular/OMAMOBILE-BUILD.md) used simulated traffic. The [SIT data helper](cellular/bearer/) routed Opus on a private test link. The [voice simulator](cellular/voice-simulation/) exercised IMS refusal. | Audio-processor startup, routing, amplifier protection, modem PCIe support, device policies, SIM registration, data, IMS and VoLTE. |

The [power review](power/) covers the USB wait, early SoC temperature monitoring and remaining battery and cooling risks. The default [lab kernel](native/ram.config) leaves the internal UFS driver and modem stack out. The experimental peripheral work is compiled separately. The lab uses QEMU's virtual hardware. Stock Android having LTE would establish nothing about LTE on this Linux build.

## Reproduce the checks

Use the [native lab instructions](native/) to build the kernel and root, start both guests and test speech in each direction. The default lab requires no phone, credentials, carrier plan or proprietary Pixel files. Keep generated keys, firmware, device images, logs and audio local.

The commands below cover the **separate offline device-tree study**. After building its fixtures, run `./run-tests.sh` for all host suites. The tests exercise synthetic data and optional local factory fixtures. They never place a call or contact a phone.

## Findings for akita MP1.0

The comparison uses the four base trees in the local Google factory image CP4A.261205.008.B2 with overlay 18. The four agree on the tested values. All four comparisons use a single firmware release.

| Area | What the compiled candidate matches | What remains |
| --- | --- | --- |
| S5300 modem | PCIe interrupts and ranges, 11 control pin locations, 108 CPIF properties, 17 I/O node definitions, three memory reservations and five shared regions | Confirm electrical polarity, clocks, power management, driver ownership and firmware compatibility. Establish SIM detection, carrier registration and voice service on a test unit. |
| Microphone and voice | The stock EP4 capture and EP5 playback endpoints use the voice driver. The Linux driver assigns them to voice too. The internal mic, in-call RX and TX and TDM ports are present. | Boot the audio processor with matching firmware. Demonstrate consented mic capture, then check routing, gain, mute, echo and latency. |
| Audio processor and speakers | 54 matching link names, port IDs and bus formats. The AoC board ID is 0x40402. The boot overlay uses 0x40406. Both amplifiers have matching SPI selects, reset and interrupt pin locations. | Validate the two speakers' physical roles and 8a-specific power, tuning, thermal and excursion protection. The amplifier nodes omit electrical settings and rails intentionally. The two DisplayPort streams and haptic codec connection are outside this study. |

The [modem comparison](cellular/contract/) found two unsupported PCIe matches and three memory coherency issues. The [disabled driver study](cellular/driver-study/) tests a possible memory mapping while refusing unverified hardware setup. The low-level modem and separate CPIF paths cannot both own the same pins. Both are disabled. The stock shared voice region VSS_AOC has no counterpart in the draft. The [modem control source](https://github.com/Somnius/linux-omarchy-mobile/blob/058a439b372f93b3118b078fb8fb6d83588b8ae5/drivers/soc/google/cpif/modem_ctrl_s5100.c#L880-L924) has conditional handling for AoC voice. The actual kernel configuration, firmware and driver ownership of the region still need verification. The role of this region in call setup is still open.

## Build and test the offline study

Install Python 3.10+, Clang and the Device Tree Compiler tools (`dtc`, `fdtoverlay`, `fdtput`). Run these commands from the repository root. The first command downloads pinned Linux source files to the ignored `upstream/` directory. No phone is needed.

```sh
python3 fetch.py
python3 build.py
python3 -m unittest -v
```

With the source files alone, the offline test verifies that 17 nodes stay disabled and the sound card has 54 links. The six comparisons against Google firmware are skipped until stock fixtures are available.

### Compare with the factory image

Use your own [Google Pixel 8a factory image](https://developers.google.com/android/images#akita) for build `CP4A.261205.008.B2`. Extract the outer archive on your computer and pass the inner ZIP to the helper. It checks two image hashes, applies overlay 18 to four trees and writes the results to the ignored `stock/` directory. It does not talk to a phone.

```sh
python3 stock.py /path/to/image-akita-cp4a.261205.008.b2.zip
python3 check.py
python3 -m unittest -v
```

### Check the sound-card binding

Tested with Python 3.12 and dtschema 2026.12. Run after building the device trees.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install dtschema==2026.12
python3 validate.py
git apply --check --directory=upstream out/akita-binding.patch
```

The schema check covers the draft AoC sound-card binding only. It also validates a temporary copy without disabled status because dt-schema can skip required properties on disabled nodes. Removing the model must cause the check to fail.

## Files and limits

- [Modem candidate](out/akita-modem.dtsi) and [audio candidate](out/akita-sound.dtsi) are generated by [build.py](build.py). All 17 hardware nodes listed in [check.py](check.py) must remain disabled. The build combines device descriptions from two experimental revisions and does not combine or install the kernel drivers.
- [Draft binding patch](out/akita-binding.patch) adds the akita compatible and uses the generic zuma fallback. The specific Pixel 8 Pro playback workaround is unproven on the 8a.
- [Regression tests](test_port.py) include incorrect pin, voice direction and board ID cases. [Results](results.txt) cover static checks only.
- GPL device tree sources are adapted from the [audio branch](https://github.com/Somnius/linux-omarchy-mobile/tree/ed41cf3c896aed3b8a1cc0d202b944318d56d02f/arch/arm64/boot/dts/exynos/google) and [modem branch](https://github.com/Somnius/linux-omarchy-mobile/tree/058a439b372f93b3118b078fb8fb6d83588b8ae5/arch/arm64/boot/dts/exynos/google). The generator uses device-tree data from both revisions. Audio link names follow the Pixel 9a binding example and were checked against the 8a. The Pixel 8 Pro amplifier definitions supplied a wiring reference.

## Hardware acceptance

Use a dedicated development unit with recoverable firmware, backed-up device data and another working phone. Test microphone input independently before powered speaker tests. Verify modem stability, SIM registration, IMS/VoLTE where required and inbound and outbound calls with intelligible two-way audio on a consenting ordinary test line. Repeat after suspend, reboot, weak-signal loss and reconnection. Ordinary calls do not verify emergency calls. Emergency-service testing requires coordination with the responsible network and authorities. Do not dial live emergency numbers as a test.

For remote hiking, cellular coverage can disappear even with fully working firmware. Follow the [National Park Service hiking guidance](https://www.nps.gov/articles/hiking-safety.htm) on leaving a trip plan and carrying a personal locator beacon.

## License and upstream work

Unless a file carries its own license notice, the code and device-tree adaptations are licensed under [GPL-2.0-only](LICENSE). The binding patch retains the [upstream schema’s dual licensing](https://github.com/Somnius/linux-omarchy-mobile/blob/ed41cf3c896aed3b8a1cc0d202b944318d56d02f/Documentation/devicetree/bindings/sound/google,gs201-aoc-sound.yaml). The upstream sources fetched locally keep their own notices. This is an independent project. See also [Omamobile’s Pixel 8a status](https://omamobile.org/devices/akita/) and the [Zuma audio work](https://github.com/omamobile/linux-omamobile/pull/313).
