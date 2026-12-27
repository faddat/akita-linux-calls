# Akita handoff checks

Run after [the five-image package validator](../README.md). This additional
check uses Python 3.10+, `fdtget` and `lz4`. It reads the unsigned components
in memory and leaves the package untouched.

```sh
python3 boot/compat/handoff.py /path/to/unsigned
python3 -m unittest discover -s boot/tests -v
```

The check reads four v4 images directly. The package validator covers the
fifth image (`dtbo`), manifest hashes and the initramfs contents. The handoff
check leaves the private vendor initramfs compressed and checks its frame
boundaries. The following requirements apply to this lab build.

| Check | Why it matters |
| --- | --- |
| [Arm64 Image header](https://docs.kernel.org/arch/arm64/booting.html) and embedded kernel configuration | Check the shipped kernel's page size, byte order and image extent. Initrd, watchdog, USB networking and compressed RAM root support must be present before modules can be loaded. |
| [Akita DT boot arguments](https://github.com/omamobile/linux-omamobile/blob/03014b76eb5179e5058bca601d03c3125556d1b6/arch/arm64/boot/dts/exynos/google/zuma-akita.dts#L87-L101) and memory | Check the initial 2 GiB bank, `rdinit=/init`, warm reset, lockup and suspend settings. The [observed bootloader handoff](https://github.com/omamobile/omamobile/blob/a82ee83a248784fe6cb8bd1c4b726eae1473d6e9/device/akita/NOTES.md#L78-L88) adds RAM banks, reservations and the initrd range at runtime. |
| [Vendor v4 layout](https://source.android.com/docs/core/architecture/partitions/vendor-boot-partitions#bootloader-support) and [bootconfig](https://source.android.com/docs/core/architecture/bootloader/implementing-bootconfig) | Check page size, command lines, one unnamed PLATFORM fragment per vendor image, DTB placement and `CONFIG_BOOT_CONFIG=y`. The static bootconfig sections are empty. Runtime parameters and their trailer come from the bootloader. |
| Legacy LZ4 for every ramdisk | AOSP specifies a contiguous vendor and generic initrd with consistent compression. Each empty placeholder must decode to an empty newc archive. |

## Observed failure modes

The [Akita first-boot log](https://github.com/omamobile/omamobile/blob/a82ee83a248784fe6cb8bd1c4b726eae1473d6e9/device/akita/BRINGUP-M1.md#L157-L172)
records an unavailable initial console. Its bootloader changed the console
arguments to `console=null`. A character device can exist even when opening
it fails. With `CONFIG_NULL_TTY` absent, the checker reminds callers that
[PID 1](../../native/init) and [the access service](../../native/akita-access)
must handle that case. It cannot verify the running services.

The [pinned packaging recipe](https://github.com/omamobile/omamobile/blob/a82ee83a248784fe6cb8bd1c4b726eae1473d6e9/bin/omamobile#L1175-L1194)
uses uncompressed empty newc archives. We tested a synthetic handoff in
QEMU arm64 `virt` with the lab kernel. We concatenated the exact ramdisk
payloads without page padding in this order.

| Vendor boot | Vendor kernel boot | Init boot | Kernel result |
| --- | --- | --- | --- |
| Raw empty newc | Legacy LZ4 synthetic initramfs | Raw empty newc | `Initramfs unpacking failed: Decoding failed` |
| Legacy LZ4 empty newc | Legacy LZ4 synthetic initramfs | Legacy LZ4 empty newc | No unpacking error |

Both runs reached the attempt to execute the synthetic `/init`. The fixture
used an absent interpreter to stop after extraction. The [pinned Linux LZ4
reader](https://github.com/omamobile/linux-omamobile/blob/03014b76eb5179e5058bca601d03c3125556d1b6/lib/decompress_unlz4.c#L105-L139)
recognizes a subsequent legacy frame. A raw newc header there does not
indicate a frame boundary. Omamobile reports a working Akita boot with its
original recipe. The QEMU test isolates a kernel input format issue and
leaves the precise in-memory layout produced by Pixel firmware unverified.

## Limits

The [Pixel kernel guide](https://source.android.com/docs/setup/build/building-pixel-kernels)
identifies Akita and documents the separate vendor kernel boot partition
on Pixel 7 and later. [Fastboot's boot command](https://android.googlesource.com/platform/system/core/+/refs/heads/main/fastboot/README.md)
describes a single downloaded boot image. We found no documented Akita
method for passing these separate images together in RAM.
[Dynamic System Updates](https://source.android.com/docs/core/ota/dynamic-system-updates)
select partitions in first-stage init, after the kernel has already started.

Passing these checks gives no evidence of AVB acceptance, safe slot state,
actual RAM placement, or physical USB enumeration. A cable disconnect can
also interrupt recovery over USB. [Akita M4 tests 41 and 42](https://github.com/omamobile/omamobile/blob/a82ee83a248784fe6cb8bd1c4b726eae1473d6e9/device/akita/BRINGUP-M4.md#L177-L183)
found cases where the USB data switch stayed open after a loss of VBUS.
This lab does not implement their hardware-specific recovery service.
