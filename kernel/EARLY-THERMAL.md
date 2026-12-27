# Optional Akita RAM kernel with the ACPM temperature driver built in

The [display lab kernel](README.md#explicit-display-lab-variant) normally
loads `gs101_acpm_tmu` from the root filesystem. The USB loader can wait
indefinitely before that filesystem arrives. This variant lets the kernel
attempt to register the four existing Zuma thermal zones during startup.

**A [physical Akita](../docs/AKITA-HARDWARE.md) reported all four SoC zones.**
Thermal limiting and shutdown remain untested. The built kernel and all
three extracted ramdisks reached Manjaro ARM in [QEMU](../native/HANDOFF.md)
with no initial console. A second run with two VMs passed encrypted direct
Opus calls, decline, mute, unmute and echo. QEMU used its virtual tree. A successful build cannot establish
that the driver binds, the sensors report valid temperatures, a cooling
device responds, or shutdown works. The battery and USB connector remain
outside those four zones. See the [power review](../power/README.md) for
the limits of the original loader and the unverified charging behavior.

## What changes

The [fragment](early-thermal.config) promotes `CONFIG_GS101_ACPM_THERMAL`
from `m` to `y` and sets a distinct release suffix. The build checks the
entire resulting config against the pinned display config with only those
two substitutions. The Akita DTB must be byte-identical by SHA-256.
This preserves the display setup, polling and trip definitions, governors,
cooling maps, storage exclusions and charger, modem and audio settings.
The recipe changes no initramfs or module loading policies.

In the pinned source, `drivers/thermal/samsung/gs101_acpm_tmu.c` gets
the parent ACPM handle, sends the TMU initialization request on channel 9
and registers a temperature callback. It calls only `init` and `read_temp`
from the TMU operations in `drivers/firmware/samsung/exynos-acpm-tmu.c`.
The transport exchanges mailbox messages. The sensor driver does not
program hardware trips, enable interrupts or write TMU registers.
Registering zones earlier may allow the existing Linux policy to act earlier.

The DT node `google,zuma-acpm-tmu` is a child of `google,zuma-acpm-ipc`.
The OF thermal framework, ACPM protocol, Exynos mailbox, APM clock
controller and SRAM support are already built in. The mailbox and shared
memory use the Zuma APM clock controller fed by the fixed oscillator.
The separate DVFS driver `CONFIG_EXYNOS_ACPM_CLK=m` remains modular.
Its CPU clock outputs are used by the CPU frequency path, so early
passive cooling cannot be assumed. The MAX17042-family gauge also
remains modular. This experiment adds no battery monitoring or charging
control to the loader.

## Build from an existing verified display tree

Run on the unprivileged Debian ARM64 builder with LLVM and LLD 19.1.7.
Use the complete, trusted output of `build-display-lab-variant.sh`,
including the immutable source, final config, DTB and installed modules.
The recipe checks the input config, DTB and relevant sensor and protocol
sources. It relies on the earlier display build for full source provenance.
Choose a new output path under an existing parent with at least 3 GiB free.

```sh
DISPLAY_BUILD=/work/kernel/akita-display-only \
VARIANT_ROOT=/work/kernel/akita-early-thermal \
JOBS=6 bash kernel/build-early-thermal.sh
```

The recipe accepts one through six jobs and refuses to reuse an output
directory. It builds an uncompressed Image, Image.gz, the Akita DTB and
all configured modules. It installs the modules inside the new private
directory and checks the built-in list, probe symbol, Zuma alias, installed
module inventory and panel module release. The sole module removed from
the display inventory is `drivers/thermal/samsung/gs101_acpm_tmu.ko`.

Use the new directory containing `kernel-out/` and `modules/` as one
`KERNEL_BUILD` input to [native assembly](../native/assemble-lab.sh).
The release is `7.3.0-rc6-akita-lab2-03014b76-display330-tmu`. Keep its
module tree with its own kernel. Checks pinned to the original display
release will reject it. The recipe records the exact configuration changes
in `config.diff` and final hashes and module count in `manifest.txt`.

## Offline verification on 2026-12-27

The six-job Debian ARM64 build passed `kernel/check-profile.sh` and
`modules_install`. All 1,803 installed modules had the new release in
their vermagic. Offline `modinfo` reported the TMU, ACPM protocol and
Exynos mailbox as built in. The decompressed Image.gz matched Image,
and the compiled DTB matched the original #330 DTB byte for byte.

| Artifact | SHA-256 |
| --- | --- |
| Final config | `67580170b21812253959cb4cf36b29f9733f8102f439a739e0b2ed290607f146` |
| Image | `c714b5d5134b33e7ebcd3e6785d6c3e704306a068ce309c5a264d6eb48c36a39` |
| Image.gz | `4e49caea18554f5c45cbb612d554c179efece7af2a6c25cd06843da45f894189` |
| zuma-akita.dtb | `5fa98670efdc178071d11b089d6a97452d524b922a4e0e7c1bc20f1e34c16037` |
