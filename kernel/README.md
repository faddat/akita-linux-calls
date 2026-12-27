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
Before that merges, the board can use the bootloader framebuffer through
simpledrm. Touchscreen support is Goodix Berlin SPI; the AK3B-specific touch
firmware also comes from the owner's factory image. The profile check covers
the USB DWC3 dual-role, NCM gadget, ACM serial, and USB audio host Kconfig
symbols. The current Akita DTS pins DWC3 to `dr_mode = "peripheral"`, so
those symbols do not establish USB host mode or make a directly attached USB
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
