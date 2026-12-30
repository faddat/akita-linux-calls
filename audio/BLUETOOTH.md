# Pixel 8a Bluetooth headset calls

**The current Akita RAM build cannot make an HFP or HSP headset call.**
An ordinary Classic Bluetooth headset could bypass the internal AoC if the
BCM4383 exchanges two-way voice packets with Linux over its UART. That
route is unverified on Akita. The [physical Iroh calls](../docs/AKITA-HARDWARE.md)
used synthetic audio over USB networking.

## What works on a virtual controller

The [offline headset lab](headset-lab/) paired two software controllers in
a separate ARM64 Linux guest. It ran two Iroh calls over one chat with
BlueZ, BlueALSA, RFCOMM signalling and SCO voice packets. Both calls
delivered the other endpoint's tone. The gateway released its audio link
after each hangup. The test also checked mute, resume and text delivery.
Both HVF and software emulation passed on an Apple Silicon Mac.

The emulator forwards SCO in software. The lab uses no Akita firmware,
UART pins, real speech or Manjaro audio policy. In particular, starting
the same BlueALSA daemon on a Broadcom controller can touch its SCO
routing. The disposable VM has no physical controller. Keep the
guest scripts and pairing policy off the handset.

## What is in the build

Offline checks on 27 December 2026 used the compiled
`7.3.0-rc6-akita-lab2-03014b76-display330-tmu` configuration, module
index and the full staged Manjaro root file list. Recheck each new image.

| Layer | Evidence |
| --- | --- |
| Controller | The [pinned board](https://github.com/omamobile/linux-omamobile/blob/03014b76eb5179e5058bca601d03c3125556d1b6/arch/arm64/boot/dts/exynos/google/zuma-akita.dts#L532-L556) uses APM USI1 `uart18`, up to 3 Mbaud. The build has H4, serdev, `hci_uart`, `btbcm` and the [owner-staged patch](../wifi/stage_bluetooth.py) `brcm/BCM.google,zuma-akita.hcd`. [Staging](../native/stage-root.sh) blacklists both driver modules for automatic loading. |
| Kernel | `CONFIG_BT=m` and `CONFIG_BT_BREDR=y` include [SCO sockets](https://github.com/omamobile/linux-omamobile/blob/03014b76eb5179e5058bca601d03c3125556d1b6/net/bluetooth/Makefile#L6-L21). `CONFIG_BT_RFCOMM` is unset. Both [BlueZ gateway profiles](https://github.com/bluez/bluez/blob/5.72/doc/org.bluez.ProfileManager.rst#L36-L57) require RFCOMM for signalling. Classic voice does not require Bluetooth LE. |
| Userspace | This image includes `bluez-libs` 5.72, PipeWire 1.0.3, its BlueZ SPA plugin and WirePlumber 0.4.14. It lacks `bluetoothd`, `bluetooth.service` and the [upstream address helper](https://github.com/omamobile/omamobile/blob/main/packages/omamobile-device-akita/bin/omamobile-bt-addr). Installed files cannot establish a running audio session. |

## Where the speech would travel

The [Broadcom UART driver](https://github.com/omamobile/linux-omamobile/blob/03014b76eb5179e5058bca601d03c3125556d1b6/drivers/bluetooth/hci_bcm.c#L668-L726)
recognizes SCO and can request a controller route. Akita omits
`brcm,bt-pcm-int-params`. The [binding](https://github.com/omamobile/linux-omamobile/blob/03014b76eb5179e5058bca601d03c3125556d1b6/Documentation/devicetree/bindings/net/bluetooth/brcm,bluetooth.yaml#L103-L115)
distinguishes PCM pins from host transport. The firmware default and
effective route after connection setup remain unknown. Linux can also
[request a data path during enhanced setup](https://github.com/omamobile/linux-omamobile/blob/03014b76eb5179e5058bca601d03c3125556d1b6/net/bluetooth/hci_conn.c#L359-L400).

If voice stays on dedicated PCM pins, ordinary PipeWire SCO sockets alone
cannot carry it. [Google's Akita mixer](https://android.googlesource.com/device/google/akita/+/85bd2e878147ac9877ee4600dd8ac9b2d7f0e0b4/audio/akita/config/mixer_paths.xml)
describes `BT_TX` and `BT_RX` routes. Their [AoC backends](../out/akita-sound.dtsi)
belong to a disabled study. The [RAM kernel](../native/ram.config)
excludes Trusty and GSA. Android routing metadata cannot settle the UART
question.

## What would establish duplex audio

1. A separate test build needs matching `CONFIG_BT_RFCOMM=m`, BlueZ,
   verified controller identity and private, volatile pairing state.
   [Akita #318](https://github.com/omamobile/linux-omamobile/pull/318)
   demonstrated pairing. [RFCOMM sockets suffice](https://github.com/omamobile/omamobile/pull/1439#pullrequestreview-6335009292)
   for signalling without TTY emulation. The open proposals
   [#833](https://github.com/omamobile/omamobile/pull/833) and
   [#1439](https://github.com/omamobile/omamobile/pull/1439) tested other
   phones. The [9a recording](https://github.com/omamobile/omamobile/pull/833#issuecomment-7230103193)
   used the phone mic. A [Pixel 7 test](https://github.com/omamobile/omamobile/blob/main/device/panther/BLUETOOTH-PLAN.md#L182-L193)
   did get headset signal.
2. Verify the phone's [Audio Gateway role](https://github.com/PipeWire/wireplumber/blob/0.4.14/src/config/bluetooth.lua.d/50-bluez-config.lua#L14-L38)
   and [native SCO sockets](https://github.com/PipeWire/pipewire/blob/1.0.3/spa/plugins/bluez5/backend-native.c#L1383-L1410).
   Use the [0.4 Lua policy format](https://pipewire.pages.freedesktop.org/wireplumber/daemon/configuration/migration.html).
   Start with HFP `hfp_ag` and [8 kHz CVSD](https://github.com/PipeWire/pipewire/blob/1.0.3/spa/plugins/bluez5/sco-source.c#L1004-L1009)
   with SCO hardware offload disabled. HSP-only hardware needs `hsp_ag`.
   Verify sustained bidirectional SCO traffic and simultaneous microphone
   and playback on that same headset with AoC absent. A2DP playback or
   a visible headset profile alone cannot establish this.
3. The [Iroh headset backend](../iroh/HEADSET.md) accepts only USB hardware.
   Bluetooth needs a separate opt-in source and sink pinned to the selected
   headset, with no default fallback, capture only after answer, mute and
   disconnect tests. The UART leaves USB NCM available for Iroh. Verify
   that combination first, then measure coexistence with PCIe Wi-Fi
   separately. Neither combination has carried headset audio here.
