# Akita kernel profile checks

The official Omamobile kernel is the best available starting tree for native
Linux on the Pixel 8a. Use an arm64 `defconfig`, then merge the shared
`kernel/configs/omamobile.config` and `device/akita/kernel.config` fragments
from the Omamobile userspace repository. Those paths are in that repository;
they are not files in the kernel repository. Run `olddefconfig`, then check
the resulting `.config` with `check-profile.sh`.

```sh
scripts/kconfig/merge_config.sh -m -O "$OUT" arch/arm64/configs/defconfig \
  /path/to/omamobile/kernel/configs/omamobile.config \
  /path/to/omamobile/device/akita/kernel.config
make O="$OUT" ARCH=arm64 olddefconfig
/path/to/akita-linux-calls/kernel/check-profile.sh "$OUT/.config" "$PWD"
```

At the time this profile was recorded, the latest public release tag was
`kernel-2026.11.24`, peeled commit
`00860bdedea46569f43602dd24fd1ca00ecb8e96`. The release source is Linux
7.3-rc6 plus Omamobile changes. Akita Wi-Fi support had merged after that tag:
kernel PR #317 (`ddf85b30d6c6fffa67fbd16858755e9a526a562a`), with a working
5 GHz test recorded on an experimental kernel. The Wi-Fi driver needs
BCM4383 files extracted by the owner from their own factory image; they are
not provided by the kernel package.

The AK3B panel/DECON driver is PR #330 and was still open at capture time.
Before it merges, the board can use the bootloader framebuffer through
simpledrm. Touchscreen support is Goodix Berlin SPI. The header of the pinned
`drivers/input/touchscreen/goodix_berlin_core.c` says the driver handles
multitouch only when firmware and configuration are already programmed in the
controller, and lists firmware/config update or flashing as unsupported. It
does not load an external touch firmware blob. The AK3B-specific touch
firmware therefore needs to be provisioned by an earlier path. The profile
check covers the USB DWC3 dual-role, NCM gadget, ACM serial, and USB audio host
Kconfig symbols. The current Akita DTS pins DWC3 to `dr_mode = "peripheral"`.
Those symbols do not establish USB host mode or make a directly attached USB
headset usable. NCM and ACM peripheral functions are the relevant USB paths
for the current Akita tree.

It does not establish modem, AoC voice, internal microphone/speaker, call,
suspend, or emergency-service behavior.

This script checks a generated config and optional source paths. It does not
fetch kernel source, select firmware, build or install a kernel, or operate a
phone.

## AoC/ALSA compile-only integration

`audio-compile-only.config` supplies the GSA, Trusty and AoC module symbols
needed to compile Omamobile PR #313. It is for an isolated compile only. It
does not change boot security, firmware, or a phone configuration. The
published Akita board DTS and the generated sound overlay keep the new AoC,
sound-card and amplifier nodes disabled.

For a reproducible port, start from the source archive whose top-level name
is `linux-omamobile-03014b76eb5179e5058bca601d03c3125556d1b6`, then apply the
full 29-commit PR #313 patch. Its last patch commit is the pinned
`ed41cf3c896aed3b8a1cc0d202b944318d56d02f` referenced in `fetch.py`. Keep
that patched source and `O=` output directory private and separate from the
normal Akita build. The patch is intentionally not stored here.

Run [build-aoc-check.sh](build-aoc-check.sh) with `KERNEL_SRC`, `OUT`,
`OMAMOBILE_CONFIG`, `DEVICE_CONFIG`, `RAM_CONFIG`, and `SOUND_OVERLAY` set.
It merges the read-only project fragments with the compile-only fragment,
runs `olddefconfig`, checks that Wi-Fi/NCM/AoC symbols survived, builds
`Image.gz`, the Akita base DTB and modules, then compiles the disabled sound
overlay as a separate test DTB without editing `zuma-akita.dts`. `JOBS` is
capped at four. No firmware or built binaries belong in this repository.

## S5300 compile-only integration check

`build-modem-aoc-check.sh` reuses the private source/output tree to compile
the existing `pcie-gs201-cp`, CPIF and shared-memory modules alongside #313,
then compiles the offline Akita audio and modem DTS candidates together. Set
`MODEM_OVERLAY` to `out/akita-modem.dtsi` and `JOBS` to at most three. The
modem fragment only enables Kconfig symbols for compilation; it does not
change the Akita board DT or make hardware nodes active.

This does not implement the missing #1271 channel-0 integration. The base
contains the shared S5300 stack but no modem `pcie_0` node in zuma. The link
driver matches gs201 and zumapro compatibles, not zuma. The candidate DTS
lists a zumapro compatible as a fallback, which is enough to compile, but it
is not evidence that an accepted zuma binding or hardware behavior is
complete. A dedicated zuma driver entry and reviewed Akita board integration
remain necessary. The pinned Somnius test-branch files were used for
comparison only and are not substituted for upstream kernel commits in this
recipe.

## Display + AoC + S5300 compile check

`build-display-aoc-modem-check.sh` is the combined compile recipe for pinned
PR #330 on the PR #313 source, with the existing S5300 modules enabled only
for compilation. It verifies the baseline archive and both patch hashes,
applies either patch if it is absent, merges the three project fragments and
the compile-only audio/modem/display fragments, then runs `olddefconfig` and
`make -j3 Image.gz exynos/google/zuma-akita.dtb modules`. It also builds a
separate DTB from the display-enabled Akita source plus the disabled audio
and modem candidate fragments.

Set `KERNEL_SRC`, `OUT`, `BASELINE_ARCHIVE`, `PR313_PATCH`, `PR330_PATCH`,
`OMAMOBILE_CONFIG`, `DEVICE_CONFIG`, `RAM_CONFIG`, `SOUND_OVERLAY`, and
`MODEM_OVERLAY`. Keep the source and output directories private; the script
changes the private kernel source by applying the pinned patches when needed.
The patch bytes are checked against SHA-256 values in the script. It builds
the full module set so modpost and module linkage run; it does not package or
install modules.

PR #330 changes only the AK3B display binding/driver, the Google DSIM/DECON
drivers, and Akita display DTS. It adds a 64 MiB reusable scanout pool below
4 GiB and hands the bootloader framebuffer to DECON/DSIM. It has no storage
path or storage configuration changes. This compile-only recipe does not
validate the pool against a live ABL memory map: PR #330 assumes the
bootloader leaves that range free and has already initialized the panel and
framebuffer. The AK3B driver checks the panel ID and avoids reset and supply
control; the device with an AK3A panel remains untested.

The Akita base DTB built by this recipe has DECON0, DSIM0 and the AK3B path
enabled. The separate diagnostic candidate DTB keeps the new AoC sound card,
AoC dependencies and modem/CPIF nodes disabled. This establishes build and DT
syntax only; it says nothing about boot, panel takeover, microphone capture,
modem behavior, or release readiness.

## Explicit display lab variant

`build-display-lab-variant.sh` creates a separate RAM-lab kernel from the
pinned 03014b76 source plus #330 only. It reuses `omamobile.config`,
`device/akita/kernel.config`, and the exact `native/ram.config` input. The
pinned #313 patch is an absence guard: the script verifies it applies forward
to the clean baseline and is not already applied, but never applies it. It
does not enable CPIF, modem, AoC, Trusty, UFS, GNSS, charger, or firmware
support. NCM and the native lab storage policy are checked after
`olddefconfig`.

This is an explicit developer variant, not the default profile. It adds the
AK3B display option and an isolated release suffix,
`7.3.0-rc6-akita-lab2-03014b76-display330`, then builds `Image.gz`, the Akita
DTB, every configured module, and a private `modules_install` tree under the
variant root. The extracted source is made read-only after applying #330.
The script refuses a nonempty variant root and caps its build at three jobs
and 5 GiB.

The display-enabled DTB relies on the bootloader leaving the scanout pool
free and handing off an already-initialized AK3B panel and framebuffer. The
lab variant does not validate the live ABL memory map or panel at runtime.

### Reproduce the display lab kernel and private lab package

These commands use the disposable ARM64 builder and work directory from
[`native/README.md`](../native/README.md). Run them from that `work/`
directory in the same shell where `repo` is set, after
`native/fetch-kernel.sh` has populated `$PWD/kernel` and the Manjaro root has
been built at `$PWD/manjaro`. Download both upstream PR patch files and check
their pinned hashes. PR #313 is passed to the recipe only as an absence guard;
this display-only variant applies #330 and does not apply #313.

```sh
kernel_sha=03014b76eb5179e5058bca601d03c3125556d1b6
(cd "$PWD/kernel" && \
  curl --fail --location --proto '=https' --proto-redir '=https' --retry 3 \
    --output pr313.patch https://github.com/derekross/linux-omamobile/pull/313.patch && \
  curl --fail --location --proto '=https' --proto-redir '=https' --retry 3 \
    --output pr330.patch https://github.com/derekross/linux-omamobile/pull/330.patch && \
  printf '%s  %s\n' \
    bff4cc9ae6a313c4c90a6edfbd92431b6c48d8abd2291441314c32f5a243abff pr313.patch \
    b2d9d042d09f2be065a76a8b48395371b26444041b6b73522a9533fd87bee0ce pr330.patch \
    | sha256sum -c -)

variant="$PWD/kernel-display-lab"
mkdir "$variant"
BASELINE_ARCHIVE="$PWD/kernel/linux-$kernel_sha.tar.gz" \
PR313_PATCH="$PWD/kernel/pr313.patch" \
PR330_PATCH="$PWD/kernel/pr330.patch" \
OMAMOBILE_CONFIG="$PWD/kernel/omamobile.config" \
DEVICE_CONFIG="$PWD/kernel/kernel.config" \
RAM_CONFIG="$repo/native/ram.config" \
VARIANT_ROOT="$variant" JOBS=3 \
  "$repo/kernel/build-display-lab-variant.sh"

fresh="$PWD/private-display-lab"
JOBS=3 "$repo/native/assemble-lab.sh" "$PWD/manjaro" "$variant" "$fresh"
(cd "$fresh/lab" && sha256sum -c SHA256SUMS)
```

Keep `$variant` and `$fresh` private. The recipe creates `$variant/kernel-out`
as a link to `$variant/out`, which gives `native/assemble-lab.sh` the
`Image`, `.config`, release file and modules tree it expects. The three
positional arguments to `assemble-lab.sh` select the normal firmware-free path.
The [owner-only board build](../native/README.md#private-board-inputs) was
also checked offline with the display variant. It must stay private.

An [optional build](EARLY-THERMAL.md) moves the SoC temperature sensor
driver into the kernel ahead of the root upload. See the
[power review](../power/) for the remaining charging and cooling issues.

## Display variant verification

The ARM64 builder produced `Image`, `Image.gz`, the Akita device tree and
1,804 installed modules. The panel module's release matched the kernel.
Offline checks verified the RAM-root binding and the five v4 image layouts.
The [static memory check](../display/) found no fixed collision for the
scanout pool in the candidate or any of the four stock trees. Dynamic
placement and vendor bootloader changes remain open questions.

Two QEMU guests with this kernel and the 431-package owner root both booted
into Manjaro, registered with the private server and passed Opus calls in
both directions, decline, mute, unmute and synthetic echo. The radio services
stayed masked. A separate clean boot exercised the [PIN screen](../native/SEAT.md)
and the regular dialer. These runs used virtio graphics and a virtual USB
tablet. They do not exercise the actual DSI panel, Goodix hardware or modem.
