# Pixel 8a offline boot image packaging

This directory contains a host-only packager for the five Android v4 images
used by Omamobile's akita device description. It consumes a user-built arm64
kernel, LZ4-compressed newc initramfs, and akita DTB. It never accesses a phone
and does not contain `fastboot`, `adb`, partition writes, AVB key material, or
an installer.

## What the result can establish

The builder reproduces the documented akita v4 layout:

| Output | Contents |
| --- | --- |
| `boot.img` | compressed arm64 kernel; no ramdisk or DTB field in header v4 |
| `init_boot.img` | empty generic ramdisk and Android OS metadata |
| `vendor_boot.img` | vendor command line and empty vendor ramdisk |
| `vendor_kernel_boot.img` | supplied DTB and supplied initramfs |
| `dtbo.img` | empty akita MP overlay entry (`board_id=0x40406`, `board_rev=0x10000`) |

The script adds no AVB footer or `vbmeta`. The supplied CP4A.261205.008.B2
factory image has signed AVB metadata: `boot` and `init_boot` have
SHA256_RSA4096 AVB footers, and `vbmeta` chains them. Omamobile's akita notes
also record footers on those two partitions. Omamobile's release notes say a
chained boot partition without its AVB footer is invalid even with an
unlocked bootloader. This output does not meet that integrity layout and is
not installable. The output is a packaging and preflight artifact only; do
not use it as a flash bundle.

The result does **not** establish a zero-write boot on akita. AOSP Fastboot's
protocol stages a downloaded image in memory for `boot`; `flash` is a distinct
command that writes a partition. That generic protocol does not prove that a
particular ABL accepts a specific boot image. AOSP's v4 boot header places
the kernel and optional ramdisk in `boot.img`; the Pixel 8a's DTB and vendor
ramdisk are in a separate `vendor_kernel_boot` partition. Linux can embed an
initramfs with `CONFIG_INITRAMFS_SOURCE`, but the AArch64 boot protocol still
expects the bootloader to pass a DTB address in `x0`. No reviewed akita source
documents how ABL would receive our alternate DTB from one temporary v4 image.
Omamobile's akita notes show a working Linux boot after placing five images
in slot B; they do not report `fastboot boot` of a custom image. Therefore
RAM-only support remains unverified for this model.

Omamobile's published install flow writes its boot images to slot B and its
root image to `userdata`. That is not a no-write alternative, and would conflict
with a phone currently running stock Android on slot B. This package does not recommend
changing slots or writing a root image.

The source project does show a RAM-only header-v0 path for OnePlus 6
(`device/enchilada/device.conf`, `BOOT_METHOD=android-v0`). That test is for
another bootloader and SoC and does not support a Pixel 8a conclusion. This
packager intentionally does not emit that image format.

## Build

Requirements: Python 3, AOSP `mkbootimg.py` and `mkdtboimg.py`, `dtc`, and
`lz4`. Use the matching `mkbootimg.py` and `mkdtboimg.py` revisions recorded
in Omamobile's `tools/toolchain.lock`; `mkbootimg.py` also needs its pinned
`gki/generate_gki_certificate.py` beside it. To fetch just those small AOSP
scripts and the matching unpacker, with SHA-256 verification, run:

```sh
python3 boot/fetch-tools.py --out /private/path/akita-boot-tools
```

Keep the tool directory private if it shares a parent with private inputs.
The fetcher also includes AOSP `avbtool.py` for read-only `info_image`
inspection of local factory images. The packager never invokes it. The
fetcher does not download any AVB key. The script sources are pinned by
`toolchain.lock.json` to AOSP `mkbootimg` revision
`4a27dd13adf9846e12d585d6fe99a375ebb58396` and `libufdt` revision
`70c20864187df19f3e7d358ca8436f77d61a3f39`.

```sh
python3 boot/build.py \
  --kernel /path/to/Image.lz4 \
  --initramfs /path/to/initramfs.cpio.lz4 \
  --dtb /path/to/zuma-akita.dtb \
  --mkbootimg /path/to/system/tools/mkbootimg/mkbootimg.py \
  --mkdtboimg /path/to/system/libufdt/utils/src/mkdtboimg.py \
  --out /path/to/new/akita-v4-images
```

`--kernel` also accepts an uncompressed arm64 `Image`, which the script packs
using the LZ4 legacy frame expected by this layout. An `Image.lz4` input is
decompressed and normalized to that same legacy frame, so modern-frame input
does not get passed through blindly. This matches Omamobile's akita v4 path,
which applies `lz4 -l -9` to the kernel `Image`. The initramfs must be a
legacy LZ4-compressed newc cpio archive (`lz4 -l -9`) with `/init` resolving to a nonempty
executable regular file. A safe in-root symlink at `/init` is accepted;
`/sbin/init` alone is not, because the configured first process is `/init`.

The two empty placeholders in `init_boot` and `vendor_boot` also use
legacy LZ4. This intentionally differs from the upstream empty raw cpio
placeholders. [AOSP's handoff requirements](https://source.android.com/docs/core/architecture/partitions/vendor-boot-partitions#bootloader-support)
call for consistent compression across concatenated ramdisks. With this
kernel in QEMU, a synthetic raw/LZ4/raw sequence produced an initramfs
decode error. The all-LZ4 sequence unpacked cleanly. An empty final archive
can hide this problem because the earlier payload may still have supplied
`/init`. QEMU cannot establish how Akita ABL assembles the ramdisks.

See the [static handoff checks](compat/) and the [QEMU test](../native/HANDOFF.md)
that boots the extracted kernel and concatenated ramdisks with `console=null`.

The output path must not already exist, and its parent must be private (no group or other
permissions). This keeps generated images out of the publishable source tree
and protects lab keys that may be present in the initramfs. `--os-version`
and `--os-patch-level` default to `17.0.0` and `2026-12`; those values match
the supplied CP4A.261205.008.B2 factory `init_boot.img` header, checked
offline.

Preflight the result offline:

```sh
python3 boot/validate.py /path/to/akita-v4-images \
  --unpack-bootimg /path/to/system/tools/mkbootimg/unpack_bootimg.py
```

Validation checks the manifest hashes, Android/vendor boot header versions,
the exact unpacked section set and placement, extracted DTB/initramfs hashes,
normalized kernel contents, empty ramdisk records, overlay contents, and
documented partition size ceilings. Validation does not contact a phone, test
ABL, validate AVB, or certify that a kernel boots.

Run the portable source-tree regression tests with:

```sh
python3 -m unittest discover -s boot/tests -v
```

They synthesize cpio, device-tree, and kernel-header fixtures in temporary
directories. `lz4` and `dtc` are required for their corresponding test groups;
those groups are skipped when a tool is unavailable.

## Evidence and provenance

- The local Python packager and verifier are GPL-2.0-only under this
  repository's license. The overlay is GPL-2.0-only per its source header.
  AOSP scripts are fetched at runtime from their upstream Apache-2.0 sources;
  they are not copied into the publishable tree.
- Omamobile `device/akita/NOTES.md`, boot image header and layout findings,
  and `device/akita/device.conf`: <https://github.com/omamobile/omamobile/tree/a82ee83a248784fe6cb8bd1c4b726eae1473d6e9/device/akita>
- Omamobile `bin/omamobile`, `cmd_images` Android-v4 path at revision
  `a82ee83a248784fe6cb8bd1c4b726eae1473d6e9`:
  <https://github.com/omamobile/omamobile/blob/a82ee83a248784fe6cb8bd1c4b726eae1473d6e9/bin/omamobile>
- Omamobile's AVB requirements and slot-B/userdata install model:
  <https://github.com/omamobile/omamobile/blob/a82ee83a248784fe6cb8bd1c4b726eae1473d6e9/docs/RELEASES.md>
- The akita empty board overlay is copied from Omamobile's
  `device/akita/akita-m1-overlay.dts` (GPL-2.0-only), with source noted in the
  file header.
- The base DTB is built from the kernel's akita DTS and goes in
  `vendor_kernel_boot.img`; it is not folded into `dtbo.img`. The dtbo image
  contains the empty MP-board overlay entry, which ABL matches by board ID
  and revision. The builder checks that the supplied base DTB has the B0 and
  B1 IPOP `/soc_compatible` entries used by akita.
- AOSP boot image layout documentation:
  <https://source.android.com/docs/core/architecture/bootloader/boot-image-header>
- AOSP vendor boot partitions documentation:
  <https://source.android.com/docs/core/architecture/partitions/vendor-boot-partitions>
- Linux documents `CONFIG_INITRAMFS_SOURCE` as a way to embed cpio contents in
  the kernel image: <https://docs.kernel.org/filesystems/ramfs-rootfs-initramfs.html>
- The AArch64 boot protocol passes the DTB address in register `x0`:
  <https://docs.kernel.org/arch/arm64/booting.html>
- AOSP Fastboot protocol separates in-memory `download`/`boot` from the
  partition-writing `flash` command:
  <https://android.googlesource.com/platform/system/core/+/refs/heads/master/fastboot/README.md>

This package contains no Google factory image components or personal device
identifiers. It carries only the empty GPL device-tree overlay and scripts.
