# Akita power and thermal review

**The tethered RAM loader can wait indefinitely.** An
[optional Akita timer](../native/LOADER-TIMEOUT.md) requests a return to
the bootloader after 600 seconds without an authenticated root. It needs
working reboot support, can fail to arm and does not monitor temperature.

The original display kernel
lacks its SoC thermal and battery gauge drivers during that wait. The
[early thermal variant](../kernel/EARLY-THERMAL.md) builds the SoC sensor
driver into the kernel. Its clock driver for CPU frequency scaling and battery
gauge still load later. A phone connected over USB may still be charging.
The [physical Akita run](../docs/AKITA-HARDWARE.md) returned SoC and battery
readings. Sensor accuracy, throttling, shutdown and battery runtime remain
untested. The following is an offline review of the
[display lab variant](../kernel/README.md) and loader recipes.

## What is available at each stage

1. **Before the root arrives.** The [RAM profile](../native/ram.config)
   excludes UFS and both MAX charger drivers. In the original display build,
   the kernel's thermal framework and CPU and device frequency cooling
   support are built in. The Zuma sensor driver (`gs101_acpm_tmu`) and
   MAX77759 fuel gauge driver (`max17042_battery`) are modules. The
   [initramfs recipe](../native/build-initramfs.sh) includes neither.
   By default, [PID 1](../native/init) waits for an upload with no overall timeout.
   Its error handler also sleeps indefinitely. Neither loop is a thermal
   safeguard. Any independent firmware or hardware protection is unverified.
2. **After switching root.** The [root packer](../native/pack-root.sh)
   includes the modules. Their aliases match `google,zuma-acpm-tmu` and
   `maxim,max77759-fg`. The DTB defines big, mid, little and GPU zones
   with passive cooling maps and critical trips. The battery and USB
   connector are outside those four zones. `CONFIG_GS201_BCL` is off.
   Turbo flags on higher CPU operating points and a 723 MHz maximum GPU
   table entry cannot establish dynamic battery limiting. Omamobile saw
   [zones and cooling devices on another build](https://github.com/omamobile/omamobile/blob/a82ee83a248784fe6cb8bd1c4b726eae1473d6e9/device/akita/BRINGUP-M5.md#L143-L173).
   Their three-minute CPU test never reached a passive trip. Driver binding,
   cooling response and shutdown remain unverified here.

## Why a reported charge level is insufficient

- The [board description](https://github.com/omamobile/linux-omamobile/blob/03014b76eb5179e5058bca601d03c3125556d1b6/arch/arm64/boot/dts/exynos/google/zuma-akita.dts#L328-L370)
  and inspected DTB leave the pack EEPROM bus disabled. The gauge lacks
  the [model and parameter properties](https://github.com/omamobile/linux-omamobile/blob/03014b76eb5179e5058bca601d03c3125556d1b6/drivers/power/supply/max17042_battery.c#L1708-L1745).
  [Omamobile's Akita report](https://omamobile.org/devices/akita/) describes
  a temperature stuck at 22.0 °C and a reading roughly four percentage
  points high without the model. A model from an earlier boot can persist.
  A single sample cannot establish calibration or identify the pack.
- [Upstream observations](https://github.com/omamobile/omamobile/blob/main/device/akita/NOTES.md#2026-11-13-battery-and-charging-m4)
  include bootloader-initiated charging and loss of the USB data path
  after unplugging. The Linux charger driver is absent here, so the charge
  settings in the DTB provide no evidence of enforced limits. The
  [gauge driver](https://github.com/omamobile/linux-omamobile/blob/03014b76eb5179e5058bca601d03c3125556d1b6/drivers/power/supply/max17042_battery.c#L215-L278)
  can infer charging from net battery current even without a registered
  supplier. That reading cannot measure USB input current or establish
  that reconnecting the tether will recover the upload.
- The [upstream module policy](https://github.com/omamobile/omamobile/blob/a82ee83a248784fe6cb8bd1c4b726eae1473d6e9/packages/omamobile-device-akita/vendor/modprobe.d/omamobile-max77759.conf)
  and the [Manjaro staging script](../native/stage-root.sh) blacklist
  `max77759_charger`, `gpio_max77759`, `nvmem_max77759` and `tcpci_maxim`
  for alias-based autoloading. The latter three are modules in this build.
  Blacklisting aliases cannot prevent every form of module loading. The upstream
  board file omits the Type-C controller. The gauge itself can
  [write alert settings on probe](https://github.com/omamobile/linux-omamobile/blob/03014b76eb5179e5058bca601d03c3125556d1b6/drivers/power/supply/max17042_battery.c#L2065-L2084).
  A RAM root does not ensure passive peripheral behavior.

Review inputs were `7.3.0-rc6-akita-lab2-03014b76-display330`, its installed
module aliases, and the following SHA-256 digests.

| Input | SHA-256 |
| --- | --- |
| Final config | `349e0c1a4eebd3ab1cd011585bb363cada5091b0b5aebd29386af1e40b05e578` |
| zuma-akita.dtb | `5fa98670efdc178071d11b089d6a97452d524b922a4e0e7c1bc20f1e34c16037` |

## Inspect an offline snapshot

Run the synthetic checks from the project root with Python 3.10 or later.

```sh
python3 -B -m unittest discover -s power -v
```

`python3 -B power/inspect_power.py SNAPSHOT` accepts a trusted static copy
with ordinary directories under `class/thermal/thermal_zoneN` and
`class/power_supply/max170xx_battery`. It ignores class symlinks and reads
only selected attributes. It has no collection step, driver commands or
device default. It omits identifiers. An empty list means no matching
zone was observed. Null values indicate unavailable or invalid fields.
A passive binding requires an observed cooling device trip index matching
a passive trip with a numeric temperature. This cannot establish actual
cooling. A successful exit only means the report was produced.

[Linux thermal attributes](https://docs.kernel.org/driver-api/thermal/sysfs-api.html)
use millidegrees Celsius. The [power supply class](https://docs.kernel.org/power/power_supply_class.html)
uses tenths of a degree Celsius, microvolts, microamps and percent.
The 22.0 °C comparison flags a previously reported value only. The tool
sets no thresholds and never grants clearance for a boot.
