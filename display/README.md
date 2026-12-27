# Pixel 8a display and touch status

See the [physical 8a report](../docs/AKITA-HARDWARE.md) for the separate
`display330-tmu` kernel with the native display driver and 60 Hz output.

## What the `03014b76` baseline contains

The supplied image is `7.3.0-rc6-akita-lab2-03014b76`. Its config has
`CONFIG_DRM_SIMPLEDRM=y`, `CONFIG_DRM_GS_DECON=m`,
`CONFIG_DRM_GS_DSIM_CMD=m`, and `CONFIG_TOUCHSCREEN_GOODIX_BERLIN_SPI=m`.
`CONFIG_DRM_PANEL_GOOGLE_AK3B` is absent. In `zuma-akita.dtb`, the 1080×2400
simple-framebuffer is present; DECON0 and DSIM are disabled; `panel0` is
disabled; and the enabled SPI20 child declares `goodix,gt9895` with 1080×2400
touch coordinates. This points to a usable bootloader framebuffer plus a
kernel touch-driver path, rather than a managed AK3B DRM panel path.

Touch has been exercised on Akita in the Omamobile bring-up notes: the
Goodix Berlin driver probed, reported corner and swipe coordinates, and
worked with the lock screen and shell. Those notes used an earlier staged
kernel with the Akita touch nodes, so they establish the driver path and
hardware result, not a test of this exact `03014b76` image. A read-only check
of the running machine can confirm whether the DRM and input devices actually
probed.

## Upstream AK3B path

As checked on 2026-12-27, [linux-omamobile PR #330 is open](https://github.com/derekross/linux-omamobile/pull/330).
It adds the AK3B panel binding/driver, DECON and DSIM changes, and Akita DTS
nodes. The PR reports device tests on an AK3B Pixel 8a at 60 and 120 Hz,
brightness control, and three package boots at 120 Hz. Its paired userspace
package change is Omamobile PR #1186. Treat this as a tested development
stack, not as merged/stable support. The project's release checklist requires
the kernel commit to be curated, built, boot-tested on each supported device,
then tagged and published; PR/test-kernel evidence alone does not satisfy it.

The supported route is the standard DRM/KMS stack: a panel driver, Samsung
DECON/DSIM drivers and device-tree description hand the already-lit boot
framebuffer from simpledrm into the native display driver. The PR describes
matching the panel ID before sending panel commands, and intentionally leaves
panel reset and supply control alone. This does not need an application-level
register poke. Do not infer 60/120 Hz mode control from the baseline merely
because DECON/DSIM modules exist in its config: the AK3B driver is absent and
the corresponding DT nodes are disabled there. The local kernel profile notes
`kernel-2026.11.24` as the latest public release tag at its capture time; the
repository currently has no GitHub Release entries, so tag availability and
channel promotion should be checked separately before calling a build stable.

## Panel and memory checks

An MP1.0 unit on CP4A.261205.008.B2 reported `google-ak3b.80801e`, matching
the panel label in the [Akita notes](https://github.com/omamobile/omamobile/blob/main/device/akita/NOTES.md).
With a single authorized USB device running Android, the optional command below
filters out unrelated boot arguments on the phone before returning the model.
This observation does not replace the driver's panel ID check.

```sh
python3 display/panel.py --read-android-panel
```

To compare a #330 candidate DTB with the four local [factory fixtures](../#compare-with-the-factory-image),
run the following in the repository root.

```sh
python3 display/check_memory.py /path/to/zuma-akita.dtb stock/full-base-*.dtb
```

The check follows the display controller's memory references and verifies the
1080 × 2400 boot framebuffer, its stride, and the 64 MiB reusable pool with
2 MiB alignment. No fixed reservation conflicted with the splash or the
allocation window from `0xc4000000` up to `0xd4000000` (exclusive). The
candidate had 16 fixed ranges, including the expected splash itself. Each
stock tree had 34. There is still a movable Wi-Fi pool in the candidate and
14 potentially competing allocations in each stock tree. These are different
configurations. The bootloader can change the final map before Linux starts.

## Integration feasibility for this baseline

The full five-commit PR #330 patch applied to the pinned `03014b76` source in
a disposable builder. The standalone driver object check is below. The
[combined check](../kernel/) also linked the modules in a separate tree.

The upstream shape looks practical: PR #330 is a five-commit kernel series,
with its DTS enabling the 64 MiB display pool, boot framebuffer, DSIM0 and
AK3B panel; its DECON mode selection explicitly accommodates the bootloader's
1080×2400 scanout. The paired open PR #1186 adds `CONFIG_DRM_PANEL_GOOGLE_AK3B=m`
and Akita's boot-time display start. The package PR reports three successful
boots on an 8a, switching to `card2` and 120 Hz. It also covers sequencing
around Plymouth, module start and restored brightness, which are outside a
kernel-config-only change.

For this baseline, the low-risk implementation route is to apply/rebase #330
to the exact kernel source matching `03014b76`, merge the AK3B Kconfig option,
then build and inspect the resulting DTB and modules. Integrate #1186 or its
equivalent device-package change so the modules are loaded in the tested
order. The source-side build confirms patch applicability and target
compilation; it does not replace binding checks, module packaging tests or the
real-device gates listed below.

## Repeatable compile-only check

`compile-check.sh` pins the supplied baseline source archive by SHA-256 and
pins the fetched PR #330 patch bytes. It makes a disposable source extraction,
enables the AK3B panel module in a copy of the baseline build config, and
builds only Akita's DTB plus the three changed driver objects with `-j2` and
LLVM 19.1.7. It requires 3 GiB or less for its working set, including the
input archive, and removes its extracted source/build tree on exit. It does
not write the input source or config and does not deploy or activate anything.

Run on the disposable Debian ARM64 builder after the [baseline kernel build](../native/).
From the repository root, point `build` to that kernel directory.

```sh
build=/path/to/work/kernel
bash display/compile-check.sh \
  "$build/linux-03014b76eb5179e5058bca601d03c3125556d1b6.tar.gz" \
  "$build/kernel-out/.config"
```

This checks patch applicability, the three required module config values,
successful DTB/object builds, and presence of the AK3B compatible and 64 MiB
display pool in the built DTB. It does not run `dtbs_check`, link modules,
build a kernel image or verify startup on hardware. Upstream's acceptance
evidence remains the separate device gates recorded by [PR #330](https://github.com/derekross/linux-omamobile/pull/330)
and [PR #1186](https://github.com/derekross/omamobile/pull/1186): display takeover,
120 Hz, brightness, and repeated boots with the package.

The official Akita port issue documents a separate `03014b76e` development
build and installed `main` userspace, while a Dec 20 report explicitly names
the #330 + #1186 build as a display test kernel. These are useful confirmation
that the baseline and experimental display stack are distinct builds.

## Read-only probe diagnostic

Run `python3 display/diagnose.py` on Linux. It reads only connector status and
modes under `/sys/class/drm`, the DRM driver's symlink name, and touch-like
input device names and driver symlink names under `/sys/class/input`. It
doesn't open input event nodes or inspect touch/key events. Use `--root` with
a fixture directory for an offline check.

Fixture tests: `python3 -m unittest discover -s display/tests` from the
repository root.
