# Pixel 8 Pro RAM kernel

This offline build produces an arm64 Linux Image, modules, a Husky device
tree and a raw Android board selector. The default tree is for a RAM loader
using USB CDC-NCM. No Pixel firmware downloads or connected phone are
needed. The [boot image lab](../boot/) checks the assembled private files.

**Hardware boot is unverified.** Removing UFS support keeps Linux from
driving the phone's UFS host. Its bootloader can still change persistent
state. A virtual machine supplies its own device tree and cannot validate
the phone's USB, memory layout, thermals, charging, screen or touch.

## Hardware match

[Google identifies Husky](https://source.android.com/docs/setup/build/building-pixel-kernels)
as the Pixel 8 Pro in the Shusky family. The [Google MP overlay](https://android.googlesource.com/kernel/devices/google/shusky/+/a88953f657282d6e52c6c0b3669ca3a890907518/dts/zuma-husky-mp.dts#15)
and [Omamobile device profile](https://github.com/omamobile/omamobile/blob/a82ee83a248784fe6cb8bd1c4b726eae1473d6e9/device/husky/device.conf#L30-L50)
agree on board ID `0x40206` and revision `0x010000`. This targets retail
MP1.0. The model name alone cannot confirm an individual phone's revision.

The [pinned board source](https://github.com/omamobile/linux-omamobile/blob/03014b76eb5179e5058bca601d03c3125556d1b6/arch/arm64/boot/dts/exynos/google/zuma-husky.dts)
supplies `google,zuma-husky`, `google,zuma`, and the B0/B1 FOPLP selectors
(product `0x9865`, major 1, minor 0 or 1, package 0). The raw MP selector
is an empty overlay. The boot lab packages it in a separate DT table.

[ram.dts](ram.dts) retains the upstream boot arguments, two watchdogs,
thermal zones and peripheral-mode USB path. It disables UFS including its
regulator, Wi-Fi PCIe, Bluetooth, the gauge and Type-C bus, haptics, flash
LED and GPU. GNSS and NFC stay disabled. [husky.config](husky.config)
adds early CPU clocks and thermal sensing to the [RAM profile](../../native/ram.config)
and excludes UFS hosts and PHYs, MAX77759 drivers and AoC services.
Shared Wi-Fi modules remain available in the module tree with no active
board device. The loader cannot rely on USB replug recovery or charging.

The default DTB keeps the 1344 × 2992 splash at `0xfac00000`. There is no
manual display register write. The panel may continue showing the splash.
The separate `zuma-husky-hk3.dtb` retains upstream DECON, DSIM, HK3,
the 64 MiB scanout pool and SALIXP touch. [Omamobile's tests](https://github.com/omamobile/omamobile/blob/a82ee83a248784fe6cb8bd1c4b726eae1473d6e9/device/husky/ROADMAP.md)
used their own userspace and panel-name gate. This candidate is for
offline review only. The boot lab rejects it. Panel identity, live memory
reservations and safe driver startup still need independent verification.

## Rebuild

Use an unprivileged account on a disposable ARM64 Debian builder with the
[native dependencies](../../native/README.md#build-once-in-an-arm64-linux-vm).
Start at the repository root and choose a new private build directory.

```sh
out="$HOME/husky-build"
JOBS=5 husky/kernel/build.sh "$out"
python3 husky/kernel/check.py --build "$out"
```

[build.sh](build.sh) verifies SHA-256 for the four public downloads. To
rebuild offline, set `INPUTS` to an absolute directory containing
`linux-03014b76eb5179e5058bca601d03c3125556d1b6.tar.gz`, `omamobile.config`,
Husky's `kernel.config` and `husky-m1-overlay.dts`. The same checks apply.
The build runs [test-artifacts.py](test-artifacts.py) on temporary copies.
Keep the build outside the repository.

To verify the three default artifacts on another host with Python 3 and
`fdtget`, use

```sh
python3 husky/kernel/check.py --dtb zuma-husky.dtb \
  --selector husky-m1-overlay.dtbo --image Image
```

The verifier checks pinned DTB and selector bytes, device properties,
release and embedded kernel configuration. Full build mode also checks
Image.gz, built-in aliases, installed module inventory and version strings.
These checks cannot authenticate the executable code of an unknown Image.

## Local results on 2026-12-27

The Debian LLVM 19.1.7 run used a private copy of a Kbuild object cache.
All 102,669 source archive entries matched, with no extra entries. A fresh
configuration and device-tree compiler reproduced both DTBs, the selector
and the configuration byte for byte. Linux and macOS each verified that
the overlay changed neither tree and rejected 28 altered or mismatched
inputs. Image hashes can vary across toolchains and build environments.

| Artifact | Verified value |
| --- | --- |
| Release | `7.3.0-rc6-husky-ram-03014b76` |
| Installed modules | 1,792 matching release strings |
| Image SHA-256 | `7db710efda558b1c0d47087b25a174d91fae45a3643430f3d5c85a969eba03ac` |
| Default DTB SHA-256 | `8b4b006d3b9d98ddb793b6aaf46c28e4b837520d1fd7d30ab670bd24b4231e19` |
| MP selector SHA-256 | `25a71972701d8012ed54de92ef3b479f310fbace457a46957da297b701a2ce1c` |
| HK3 candidate SHA-256 | `882304ae1724f351aa49b850ea67d456329c76296adddeeb1fd72dd924b63d89` |
