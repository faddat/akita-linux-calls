# Pixel 9 Pro XL RAM kernel

This recipe builds a Linux arm64 Image, kernel modules, a Komodo device
tree and a raw MP selector overlay. It uses the RAM-root configuration in
[native](../../native/), including USB CDC-NCM and QEMU virtio. It needs
no Pixel firmware files or connection to a phone.

**Experimental, offline only.** The board tree has never been booted by
this project on a Pixel 9 Pro XL. QEMU supplies its own hardware description.
The kernel cannot drive the phone's UFS host. The bootloader can still
change persistent state. These files alone cannot start Linux on a phone.

## Board evidence

[AOSP](https://source.android.com/docs/setup/build/building-pixel-kernels)
identifies `komodo` as the Pixel 9 Pro XL in the `caimito` kernel family.
[Omamobile's device matrix](https://github.com/omamobile/omamobile/blob/main/docs/DEVICES.md)
lists the Tensor G4 port as in review. The author of
[kernel change 276](https://github.com/omamobile/linux-omamobile/pull/276)
reports a hardware boot of a predecessor. The reviewed
[board source](https://github.com/oscarluke/linux-omarchy-mobile/blob/cfe66f268b1d5c21e55180869eb78db3bc82454d/arch/arm64/boot/dts/exynos/google/zumapro-komodo.dts)
is experimental. This recipe uses just that board file on top of the
shared kernel sources. It does not apply the Fold changes in that review.

| Field | Expected value |
| --- | --- |
| Model and compatible strings | Google Pixel 9 Pro XL, `google,zumapro-komodo`, `google,zumapro` |
| Four SoC selectors | Product `0x9875`, major 0, minor 0 or 1, FOPLP 0 or IPOP 1 |
| MP board selector | ID `0x60806`, revision `0x010000` |
| Framebuffer reservation | `0xfac00000`, 1344 × 2992 × 4 bytes |
| Early gadget controller | `/soc/usb@11210000`, high-speed USB 2 peripheral |

The [Google MP DTS](https://android.googlesource.com/kernel/devices/google/caimito/+/38a058681d6cefbb95200dc8a5348939773eb9d6/dts/zumapro-komodo-mp.dts#17)
and [community descriptor](https://github.com/oscarluke/omarchy-mobile/blob/743ee76fc0cff73cf52e1d38866fbd407768ec11/device/komodo/device.conf)
agree on the MP selector. These describe a source variant. Matching a
particular handset's hardware revision, stock DTBO, framebuffer layout
and bootloader handoff requires independent evidence from that handset.
The selector is an empty device-tree overlay. It is not an Android DTBO
partition image.

[ram.dts](ram.dts) requests the initramfs and disables the UFS controller,
PHY, UFS sysreg, pin controller and regulator. It preserves the framebuffer
reservation and disables DECON because the reviewed driver lacks the
Komodo panel mode. Touch, Type-C control, Wi-Fi and GPU remain disabled.
The build takes no touch or GPU test overlays. USB enumeration, physical
display and input, thermal response, charging, sound, wireless networking
and mobile service remain unverified. The companion
[bring-up record](https://github.com/oscarluke/omarchy-mobile/blob/743ee76fc0cff73cf52e1d38866fbd407768ec11/device/komodo/BRINGUP-M1.md)
describes a separate integration build.

## Rebuild on ARM64 Linux

Use the [native build dependencies](../../native/README.md#build-once-in-an-arm64-linux-vm)
and a normal user in an isolated ARM64 Linux build VM. Run from the
repository root with a new output directory outside the checkout.

```sh
out="$HOME/komodo-build"
JOBS=4 komodo/kernel/build.sh "$out"
python3 komodo/kernel/check.py --build "$out"
dtb="$out/kernel-out/arch/arm64/boot/dts/exynos/google/zumapro-komodo.dtb"
python3 komodo/kernel/test-artifacts.py "$dtb" "$out/komodo-m1-overlay.dtbo" \
  "$out/kernel-out/arch/arm64/boot/Image"
```

[build.sh](build.sh) verifies all four downloads before extraction. For an
offline rebuild set `INPUTS` to an absolute directory containing
`linux-03014b76eb5179e5058bca601d03c3125556d1b6.tar.gz`, `omamobile.config`,
`zumapro-komodo.dts` and `komodo-m1-overlay.dts`. The SHA-256 checks also
apply to local inputs. [komodo.config](komodo.config) is the last fragment.
The output layout matches [assemble-ram.sh](../../native/assemble-ram.sh).

To check a copied set on a host with Python 3 and `fdtget`, run

```sh
python3 komodo/kernel/check.py --dtb zumapro-komodo.dtb \
  --selector komodo-m1-overlay.dtbo --image Image
```

The checker reads the configuration embedded in the raw Image. It follows
the DTB's USB PHY, clock, PMU, ACPM mailbox, SRAM, S2MPG14 supply and
watchdog references and checks the CPU thermal sensor assignments. Full
build mode also checks the compressed kernel, built-in driver aliases,
installed module inventory and every module's kernel release. The tests
use `fdtoverlay` and `fdtput` on temporary copies. These static checks
cannot confirm device initialization or authenticate an unknown build.

## Local verification on 2026-12-27

The ARM64 builder ran LLVM 19.1.7 and Kbuild on a separate copy of a
matching object cache. All 102,669 entries of the original source archive
matched the source directory with no extra entries. A fresh configuration
and fresh device-tree compiler reproduced the configuration, DTB and raw
overlay hashes. The complete kernel build used the cache. Rebuilding on
another toolchain or with different build metadata can change the hashes.

| Artifact | Verified value |
| --- | --- |
| Kernel release | `7.3.0-rc6-komodo-ram-03014b76` |
| Installed modules | 1,797 matching release strings |
| Image SHA-256 | `f08ada6f8ec20fdee31149a78b294654afc393c19db7b21a2b641a6e15aeacb5` |
| DTB SHA-256 | `2011e9e59849dd26490e2fb0320fd37e6d14470d1fcff03aa89daf97012adcdd` |
| Selector SHA-256 | `22889c75db6e251dffda18e08669f1e4920aa3cb7da674689200361f5c3bca03` |

Applying the empty overlay preserved every DTB byte. Linux and macOS
accepted the original artifacts and rejected all 13 altered fixtures.
