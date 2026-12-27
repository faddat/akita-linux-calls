# Pixel 8 Pro boot image lab

**Offline only. Do not install these unsigned images.** This lab builds and
checks five host files for an experimental Manjaro RAM boot on Husky MP1.0.
The loader contains a private SSH host key. Keep the board, all images and
the manifest private and outside the source tree.

## What the bootloader needs

The [Husky bring-up report](https://github.com/omamobile/omamobile/blob/a82ee83a248784fe6cb8bd1c4b726eae1473d6e9/device/husky/BRINGUP-M1.md#L82-L110)
describes an unlocked Pixel 8 Pro rejecting the development kernel on slot B
without AVB footers. Tests 6–8 isolated the need for footers on both
`boot` and `init_boot`. The report describes chained partitions at rollback
locations 2 and 4 respectively, and direct hash descriptors for the other
three images. [Google's Zuma configuration](https://android.googlesource.com/device/google/zuma/+/ed3585cd0d6b98a63034833ad7fac992b41e7bd9/BoardConfig-common.mk#178)
also specifies those locations. The configuration uses test keys. It cannot
authenticate a particular retail release. The lab adds no AVB footers,
signing keys, signatures or `vbmeta`.

[Omamobile reached USB, SSH and a console](https://github.com/omamobile/omamobile/blob/a82ee83a248784fe6cb8bd1c4b726eae1473d6e9/device/husky/BRINGUP-M1.md#L6)
with its own kernel and init after writing partitions. The
[Android v4 boot header](https://source.android.com/docs/core/architecture/bootloader/boot-image-header#boot-image-header-version-4)
has no DTB field. The separate DTB, overlay and loader below are essential
to this design. We have no evidence that a single temporary image can
supply all three to Husky. Disabling UFS in Linux cannot prevent earlier
bootloader writes. Hardware boot and zero-write operation remain unverified.

## Run on the host

From the repository root, the fixture tests need only Python 3.10 or newer.

```sh
python3 -B -m unittest discover -s husky/boot -v
```

For a full check, set `LAB` to the private directory containing the assembled
`board`, `BUILD` to the [Husky kernel build directory](../kernel/) and
`TOOLS` to the local AOSP scripts prepared by the
[shared fetcher](../../boot/fetch-tools.py). Install `fdtget`, `lz4` and
`ssh-keygen` on the host. Use a fresh output path under an owner-only
directory. The example takes the lab header month from Google's December
2026 listing. No connected phone, Google image or Android build detection
is involved.

```sh
umask 077
python3 -B husky/boot/lab.py build --board "$LAB/board" \
  --selector "$BUILD/husky-m1-overlay.dtbo" --tools "$TOOLS" \
  --reference CP4A.261205.008.B2 --out "$LAB/unsigned+"
python3 -B husky/boot/lab.py check --board "$LAB/board" \
  --selector "$BUILD/husky-m1-overlay.dtbo" \
  --reference CP4A.261205.008.B2 --out "$LAB/unsigned+"
```

Both commands run the [private board check](../../native/board_check.py)
with `--device husky` and the [kernel, DTB and selector check](../kernel/check.py).
The loader and Image must agree on release `7.3.0-rc6-husky-ram-03014b76`.
The builder stages four [hash-pinned AOSP scripts](../../boot/toolchain.lock.json),
packs all five images and reads each back with AOSP's unpacker or DT table
reader. The [independent layout check](layout.py) compares every byte with
the original inputs, including headers, table records and padding. Use the
same LZ4 encoder for both commands as the check recompresses the kernel
and both empty archives. A manifest change, extra file, hard link, symlink
or group-readable output also fails the check.

### Reproduce the August 2026 reference

Reuse the same private board, selector and tools. The August catalog entry
sets the lab header month to `2026-08`. Use a separate output directory
to preserve the December package. If `unsigned-august` already exists,
run just the check.

```sh
umask 077
python3 -B husky/boot/lab.py build --board "$LAB/board" \
  --selector "$BUILD/husky-m1-overlay.dtbo" --tools "$TOOLS" \
  --reference CP2A.260805.005 --out "$LAB/unsigned-august"
python3 -B husky/boot/lab.py check --board "$LAB/board" \
  --selector "$BUILD/husky-m1-overlay.dtbo" \
  --reference CP2A.260805.005 --out "$LAB/unsigned-august"
```

The pinned AOSP tools and independent layout check passed for August.
Four images matched December byte for byte. Only the month at byte
offset 16 changed in `init_boot.img`. The manifest records the new
reference, month and image hash. Checking either package with the other
month's reference failed on `init_boot.img` as expected.

### Mac verification on 2026-12-27

With the December reference, Python 3.11.15 and 3.12.3 produced byte-identical
images and manifests using LZ4 1.11.1. The checked inputs were a 43,457,024-byte
arm64 Image, 3,415,838-byte loader, 51,149-byte DTB and 191-byte raw selector.
The Mac's independently compiled selector matched the Linux build. The
16 fixture tests passed under both interpreters. The pinned AOSP tools also
round-tripped synthetic images for all seven catalog months.

## Image layout

[Google's partition definitions](https://android.googlesource.com/device/google/zuma/+/ed3585cd0d6b98a63034833ad7fac992b41e7bd9/BoardConfig-common.mk#397)
match [reported retail sizes](https://github.com/omamobile/omamobile/blob/a82ee83a248784fe6cb8bd1c4b726eae1473d6e9/device/husky/NOTES.md#L364).
These are upper bounds. The unsigned outputs retain only page padding.

| Image | Limit | Header and contents |
| --- | ---: | --- |
| `boot.img` | 64 MiB | Android v4, 4096-byte alignment, legacy LZ4 arm64 Image |
| `init_boot.img` | 8 MiB | Android v4, 4096-byte alignment, Android 17 lab metadata, empty newc |
| `vendor_boot.img` | 64 MiB | Vendor v4, 2048-byte pages, Husky command line, empty PLATFORM ramdisk |
| `vendor_kernel_boot.img` | 64 MiB | Vendor v4, 2048-byte pages, one Husky DTB and one PLATFORM ramdisk carrying the loader |
| `dtbo.img` | 16 MiB | DT table v0, 4096-byte pages, one empty MP overlay |

The split follows the [Husky profile](https://github.com/omamobile/omamobile/blob/a82ee83a248784fe6cb8bd1c4b726eae1473d6e9/device/husky/device.conf#L30-L65)
and [Omamobile image builder](https://github.com/omamobile/omamobile/blob/a82ee83a248784fe6cb8bd1c4b726eae1473d6e9/bin/omamobile#L1160-L1194).
The lab compresses both empty newc archives with legacy LZ4 to match the
loader, following [AOSP's requirement for concatenated ramdisks](https://source.android.com/docs/core/architecture/partitions/vendor-boot-partitions#bootloader-support).
The vendor command line includes the profile's splash and Plymouth arguments.
The bring-up report found that the bootloader used the DTB's `/chosen/bootargs`
in its tests. The kernel check verifies that property separately.

## Identifying the target

[Google names the board Husky](https://android.googlesource.com/device/google/shusky/+/a3188edbe84db3d3a2269db543c215d2d739f367/husky/BoardConfig.mk#26).
The [shared family list](https://android.googlesource.com/device/google/shusky/+/a3188edbe84db3d3a2269db543c215d2d739f367/board-info.txt)
also accepts Shiba and Ripcurrent. Google's [radio models](https://support.google.com/pixelphone/answer/7158570?hl=en)
are GC3VE, G1MNW and GE9DP. Neither family nor radio model establishes
a handset's board revision or SoC package.

- [Google's FOPLP base tree](https://android.googlesource.com/kernel/devices/google/zuma/+/eb90f2862e78b4c409ff992e116c44e81f836e9e/dts/zuma-b0-foplp.dts#10)
  carries two `/soc_compatible` entries for product `0x9865`, major 1,
  minor 0 or 1, package mode 0. The Linux DTB uses
  `google,zuma-husky` and `google,zuma`. Akita uses IPOP package mode 1.
- [Google's Husky MP overlay](https://android.googlesource.com/kernel/devices/google/shusky/+/a88953f657282d6e52c6c0b3669ca3a890907518/dts/zuma-husky-mp.dts#14)
  specifies board ID `0x40206` and revision `0x10000`.
  [Shiba MP](https://android.googlesource.com/kernel/devices/google/shusky/+/a88953f657282d6e52c6c0b3669ca3a890907518/dts/zuma-shiba-mp.dts#14)
  uses `0x40306`. Akita uses `0x40406` and Komodo uses `0x60806`.
- The [October reference phone](https://github.com/omamobile/omamobile/blob/a82ee83a248784fe6cb8bd1c4b726eae1473d6e9/device/husky/NOTES.md#L338-L339)
  selected base DTB 2 and overlay 8 of 19, consistent with
  [Google's overlay order](https://android.googlesource.com/kernel/devices/google/shusky/+/a88953f657282d6e52c6c0b3669ca3a890907518/constants.bzl#7).
  The lab table contains just entry zero. Its raw selector leaves the Linux DTB unchanged.

## Stock archive identity and recovery limits

[The catalog](catalog.py) pins the seven Android 17 Husky rows from Google's
[factory](https://developers.google.cn/android/images?hl=en#husky) and
[full OTA](https://developers.google.cn/android/ota?hl=en#husky) tables
as reviewed on 2026-12-27. It compares the SHA-256 over a complete local
outer archive, without opening any member. Build suffix and archive kind
must match. Other devices can share the same build ID with different hashes.

```sh
python3 -B husky/boot/catalog.py --build CP4A.261205.008.B2 --kind factory "$FACTORY_ZIP"
python3 -B husky/boot/catalog.py --build CP4A.261205.008.B2 --kind ota "$FULL_OTA_ZIP"
```

A match identifies the file only. The release month can differ from the
security patch level. [Google's May 2025 warning](https://developers.google.com/android/images)
explicitly includes Pixel 8 Pro. That update raised the bootloader rollback
version, and fallback to an older inactive slot could leave a phone unable
to boot. Recovery planning requires a separate backup and current evidence
of product, hardware revision, build, security patch, verified boot state,
both slots' bootloader versions, bootability, success and recovery media.
An unknown fallback slot remains a stop condition. No rollback index is
inferred from the catalog or lab header.
