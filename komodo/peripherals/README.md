# Komodo display, touch and USB study

The **stage 1 RAM kernel** is a separate offline experiment for the Pixel
9 Pro XL. It keeps the bootloader framebuffer, asks DECON to refresh it
and lets simpledrm draw. It includes the Synaptics touchscreen and USB
networking drivers. It has no Linux UFS host and no active modem, Wi-Fi,
Bluetooth, GPU, charger or gauge. No firmware files are bundled. It has
not run on a handset. A QEMU virt machine cannot test this device tree.

## What changed and why

The [baseline](../kernel/) uses the [first Komodo board proposal](https://github.com/omamobile/linux-omamobile/pull/276)
with display and touch disabled. This separate profile uses the
[second board proposal](https://github.com/omamobile/linux-omamobile/blob/497a8b8cd95ab4824f6499c0aebe1ca2aaa5b8f4/arch/arm64/boot/dts/exynos/google/zumapro-komodo.dts).
The [author's boot report](https://github.com/omamobile/linux-omamobile/pull/454#issuecomment-7932791667)
records a USB gadget, input events and a 1344 × 2992 compositor capture
through the normal bootloader. That report also records a scanout-size
error and a failed audio service. The author checked the capture for that
boot. A separate long-running test reported an updating panel and swipes.

**Display.** The [shared driver](https://github.com/omamobile/linux-omamobile/blob/03014b76eb5179e5058bca601d03c3125556d1b6/drivers/gpu/drm/google/gs-decon.c)
selects the Pixel 9a's 1080 × 2424 mode for Tensor G4. Its size check
precedes the refresh trigger, even in stage 1. [display.py](display.py)
takes the Komodo mode table from [Luke's change](https://github.com/oscarluke/linux-omarchy-mobile/commit/59328a18af4ed26e084dc8b32138d14a173b7e0d).
Its timings match the [Google KM4 driver](https://android.googlesource.com/kernel/google-modules/display/panels/caimito/+/88db832cc8bec5fcf17b5a9947e846e23140795b/panel-gs-km4.c#2355).
Clang uses a private copy for this one compilation unit.

On Komodo the modified probe refuses any mode except
`gs_decon.stage=1` before mapping display registers. It checks the
1344 × 2992 scanout, 32-bit RGB format, 5376-byte stride and splash
allocation at `0xfac00000` before using the existing interrupt and
trigger code. There are no new register writes. The actual trigger still
uses the kernel's hardware writes. A different handoff could leave the
display blank. The driver assumes the bootloader left the display powered.
The [device package review](https://github.com/omamobile/omamobile/pull/1537)
reports a hang during KMS takeover without DSI. The later boot report
describes a frozen logo when a vendor argument overrode stage 1.
Keep the vendor command line at `gs_decon.stage=1`. There is no KM4
panel command path, brightness control or refresh-rate switching here.

**Touch.** The [Google Caimito touch wiring](https://android.googlesource.com/kernel/devices/google/caimito/+/38a058681d6cefbb95200dc8a5348939773eb9d6/dts/zuma-caimito-common-touch.dtsi)
and the [Komodo include](https://android.googlesource.com/kernel/devices/google/caimito/+/38a058681d6cefbb95200dc8a5348939773eb9d6/dts/zumapro-komodo-common.dtsi)
support SPI20 at 10 MHz, GPN0[0] interrupt, active-low GPP1[1] reset,
3.3 V LDO4M and 1.8 V LDO25M. The #454 tree holds reset as USI2 switches
to SPI and lets the Synaptics TCM driver release it. The RAM profile
leaves out the security processor and audio DSP. This exact combination
still needs verification of touch events and screen orientation.

**USB.** DWC3 at `11210000.usb` is a high-speed USB 2 peripheral with
four HSI0 clocks and two S2MPG14 supplies. The [Google Android USB tree](https://android.googlesource.com/kernel/devices/google/caimito/+/38a058681d6cefbb95200dc8a5348939773eb9d6/dts/zuma-caimito-usb.dtsi)
also describes a Samsung eUSB repeater and Type-C controls. The Linux
proposal depends on the bootloader's repeater setup. This experiment
additionally disables the Type-C controller, gauge and charger. A cable
replug or a cold power-on may behave differently. There is no proof that
a physical USB client can reach the RAM loader.

## Rebuild and check

Use the [unprivileged arm64 Linux builder](../../native/README.md#build-once-in-an-arm64-linux-vm),
LLVM 19, device-tree-compiler and a fresh output directory outside the
checkout. The explicit flag selects this experimental build.

```sh
out="$HOME/komodo-stage1"
JOBS=5 komodo/peripherals/build.sh --stage1 "$out"
python3 -B komodo/peripherals/check.py --build "$out"
dtb="$out/kernel-out/arch/arm64/boot/dts/exynos/google/zumapro-komodo.dtb"
python3 -B komodo/peripherals/test-stage1.py "$dtb" "$out/komodo-m1-overlay.dtbo" \
  "$out/kernel-out/arch/arm64/boot/Image"
```

[build.sh](build.sh) verifies five pinned inputs. For a local rebuild
set `INPUTS` to an absolute directory with the shared kernel tarball,
`omamobile.config`, `komodo-m1-overlay.dts`, the **#454** version of
`zumapro-komodo.dts`, and `stage-km4.c` from the pinned commit. Kbuild
creates `kernel-out`, stripped modules and a raw overlay. No boot image
installation or radio driver experiment runs as part of the build.

For copied artifacts use the raw kernel and empty selector overlay.

```sh
python3 -B komodo/peripherals/check.py --image Image \
  --dtb zumapro-komodo.dtb --selector komodo-m1-overlay.dtbo
```

The checker pins this exact compiled tree. A changed DTB needs a new
review. It checks the embedded kernel configuration and the probe guard
string. Full build mode checks aliases and module releases as well. These
checks detect mix-ups and do not authenticate arbitrary third-party files.

### Offline results on 2026-12-27

The full build reused a private copy of the object cache. A fresh
configuration, device-tree compiler, DECON object and Synaptics driver
object all reproduced their respective outputs byte-for-byte. macOS
and Linux accepted the stage 1 files, rejected mixed kernel profiles
and rejected all 13 altered fixtures. The empty MP selector left the
DTB unchanged.

| Artifact | Result |
| --- | --- |
| Kernel | `7.3.0-rc6-komodo-ram-stage1-03014b76` |
| Installed modules | 1,795 with matching kernel release |
| Image SHA-256 | `1de3c521a1cf1ca405c1972f75a6d09b365931fc94612b2fc0b5742fd5b7af31` |
| DTB SHA-256 | `45c485cf080d5bcf36a274aa54bc62805534a613ecc6e959b56f24c8bedbe71d` |

## Separate Wi-Fi and sleep evidence

- [Kernel review 459](https://github.com/omamobile/linux-omamobile/pull/459)
  reports a separate normal boot on a Komodo with BCM4390 rev 5, a
  successful network association, 20 of 20 router pings and a Bluetooth
  scan. That reviewer also reports a reset when bringing up PCIe after
  kexec. The exact revision on another handset is unknown.
- The [reviewed board](https://github.com/marksikorsky/linux-omamobile/blob/a430cb5da0bb7cdd65a42c6a73a6e7dfc8afc2a4/arch/arm64/boot/dts/exynos/google/zumapro-komodo.dts)
  places PCI `14e4:4438` on PCIe1 behind GPH3[4] with a 150 ms delay,
  a restricted DMA pool and ASPM disabled. Its revised drive strength 0
  agrees with Google's [X1 pin setting](https://android.googlesource.com/kernel/devices/google/caimito/+/38a058681d6cefbb95200dc8a5348939773eb9d6/dts/zuma-caimito-wlan.dtsi).
  Bluetooth uses the APM UART. The #459 driver adds three revision-specific
  firmware names and BCM4390 initialization missing in the shared kernel.
  The matching radio firmware and calibration files remain absent.
- [WIFI-SLEEP.md](https://github.com/omamobile/omamobile/blob/a82ee83a248784fe6cb8bd1c4b726eae1473d6e9/device/komodo/WIFI-SLEEP.md)
  reports three 60-second s2idle cycles on a **different** development
  kernel, on external power with the modem off. A hook detached the
  Wi-Fi host and restored it on wake. Station traffic recovered each
  time, P2P did not. Existing connections and wake over Wi-Fi are lost.
  There is no sleep-hook installation, modem test or suspend qualification
  here.

Optional, isolated source check for [Luisyr's Wi-Fi changes](https://github.com/marksikorsky/linux-omamobile/commit/6dc4fedc1bb0c9fd2f00e6a515381f47f876fc0f)
and [Bluetooth changes](https://github.com/marksikorsky/linux-omamobile/commit/f008664cd5ff93e5a94f60b03b7d9e0ab2086f37)
as tested in #459. Use a completed stage 1 build and a separate, new
output directory.

```sh
python3 -B komodo/peripherals/radio-objects.py --compile-only \
  --linux "$out/linux" --stage1 "$out" --out "$HOME/komodo-radio-objects" \
  --download-sources
```

The script accepts `--inputs /absolute/source/cache` in place of the
download flag. Both modes verify SHA-256 pins. The compile-only check
passed with W=1 for five ARM64 driver objects and verified firmware name
strings for a0, b0 and b1 and the Bluetooth match. The radio board
description is read as text only. No radio-enabled DTB, loadable modules,
firmware files or deployable image are produced by this check.
