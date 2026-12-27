# Pixel 9 Pro XL boot image lab

**Offline only. Do not install these images.** The lab checks a Manjaro ARM
kernel handoff for the production Pixel 9 Pro XL (`komodo`). It writes only
host files. The five unsigned images have no AVB metadata or trusted signing
chain. The private ramdisk contains a lab SSH host key. Keep the entire output
outside the repository.

## What has booted

[Omamobile's third-party report](https://github.com/oscarluke/omarchy-mobile/blob/743ee76fc0cff73cf52e1d38866fbd407768ec11/device/komodo/BRINGUP-M1.md#L186-L215)
describes three unsuccessful temporary boot attempts. A later
[rescue build reached USB SSH](https://github.com/oscarluke/omarchy-mobile/blob/743ee76fc0cff73cf52e1d38866fbd407768ec11/device/komodo/BRINGUP-M1.md#L258-L282)
with UFS disabled **after five boot partitions had been written**.
A separate [local graphical build](https://github.com/omamobile/omamobile/pull/914)
used a persistent root. These results belong to the community development
builds. The [kernel review](https://github.com/omamobile/linux-omamobile/pull/276)
distinguishes its older smoke test from the proposed kernel revision.

Disabling UFS in our Linux kernel cannot prevent earlier bootloader writes.
Android boot header v4 has no DTB field. Komodo needs the separate DTB and
overlay below. There is no demonstrated way here to supply that complete
handoff in a single temporary boot image. No hardware boot is claimed.

## Run the offline lab

The portable tests use Python 3.10+ only. They compare synthetic sections
against digests generated with pinned AOSP tools, then test individual
header, padding, payload, manifest, privacy and archive failures.

```sh
python3 -B -m unittest discover -s komodo/boot -v
```

For the full check, start in the repository root. Set `LAB` to the private
directory produced by [Komodo assembly](../../native/BOARDS.md), `BUILD` to its
[Linux build directory](../kernel/), and `TOOLS` to the local AOSP tools
directory from [the shared fetcher](../../boot/fetch-tools.py). The host
needs `fdtget`, `lz4` and `ssh-keygen`. The output directory must be new.

```sh
umask 077
python3 -B komodo/boot/lab.py build --board "$LAB/board" \
  --selector "$BUILD/komodo-m1-overlay.dtbo" --tools "$TOOLS" \
  --reference CP4A.261205.008.B2 --out "$LAB/unsigned+"
python3 -B komodo/boot/lab.py check --board "$LAB/board" \
  --selector "$BUILD/komodo-m1-overlay.dtbo" \
  --reference CP4A.261205.008.B2 --out "$LAB/unsigned+"
```

`--reference` selects a **lab header month** from a Google release row.
The example uses December 2026. It establishes neither the Android build on
any connected phone nor its security patch level or rollback state.

Both commands use the [private board checker](../../native/board_check.py)
to verify that the kernel release in the ramdisk matches the Image. Only
these exact releases may select a checker and vendor header.

| Kernel release | Static checker | Complete vendor command line |
| --- | --- | --- |
| `7.3.0-rc6-komodo-ram-03014b76` | [Original](../kernel/check.py) | `console=tty0 clk_ignore_unused pd_ignore_unused printk.devkmsg=on bootconfig` |
| `7.3.0-rc6-komodo-ram-stage1-03014b76` | [Display stage 1](../peripherals/check.py) | `gs_decon.stage=1` |

The stage 1 DTB has its own [chosen boot arguments](https://github.com/marksikorsky/linux-omamobile/blob/497a8b8cd95ab4824f6499c0aebe1ca2aaa5b8f4/arch/arm64/boot/dts/exynos/google/zumapro-komodo.dts#L43-L52).
A [normal boot report](https://github.com/omamobile/linux-omamobile/pull/454#issuecomment-7932791667)
records that vendor arguments followed the DT arguments and an overriding
stage 2 argument left the logo on screen. The reported working vendor header
contained only the stage 1 argument. This lab requires that exact header
and a stage 1 DTB. The bootloader can still add arguments at runtime.
The second manifest records its kernel release and vendor command line.
There is no profile or command-line option for stage 2.

The builder verifies the [AOSP script hashes](../../boot/toolchain.lock.json)
and stages only the three required scripts. The independent [layout check](layout.py)
reconstructs every expected byte, including padding, from the original board
inputs. The check also requires an exact manifest and an owner-private output
directory. Use the same LZ4 encoder for both runs because the comparison
recompresses the kernel and empty ramdisk.

### Local result on 2026-12-27

The five-file build for kernel `7.3.0-rc6-komodo-ram-03014b76` reproduced
byte for byte using Python 3.11 and 3.12 on the same host with LZ4 1.11.1.
The pinned AOSP unpacker recovered a kernel matching the original after
decompression, a 50,467-byte DTB and a 3,415,772-byte loader ramdisk. Both
placeholders decoded to the same empty newc archive. The 191-byte raw
selector matched the single table entry. No Google firmware is needed for
these checks.

The same unpacker recovered the stage 1 Image, 53,226-byte DTB and
3,415,776-byte ramdisk unchanged. The only nonempty command line among the
four boot headers was `gs_decon.stage=1` in `vendor_boot`. Each package failed
when checked against the other board bundle. These checks concern host files
only. They cannot confirm display scanout, touch or bootloader behavior.

## Layout and identity

The [Google platform configuration](https://android.googlesource.com/device/google/zumapro/+/54b152eac025ecbb00a9b156d57dc45824ac04ae/BoardConfig-common.mk#396)
and a [November MP1.0 inventory](https://github.com/oscarluke/omarchy-mobile/blob/743ee76fc0cff73cf52e1d38866fbd407768ec11/device/komodo/BRINGUP-M1.md#L52-L82)
agree on these ceilings. The contents follow the
[Komodo profile](https://github.com/oscarluke/omarchy-mobile/blob/743ee76fc0cff73cf52e1d38866fbd407768ec11/device/komodo/device.conf)
and [Omamobile v4 split](https://github.com/omamobile/omamobile/blob/a82ee83a248784fe6cb8bd1c4b726eae1473d6e9/bin/omamobile#L1160-L1194).
We compress both empty ramdisks with legacy LZ4 too, to match the main
initramfs when concatenated. The [shared lab notes](../../boot/) explain why.

| Image | Ceiling | Unsigned lab contents |
| --- | ---: | --- |
| `boot.img` | 64 MiB | Android v4, 4096-byte alignment, legacy LZ4 arm64 Image |
| `init_boot.img` | 8 MiB | Android v4, Android 17 lab metadata and empty newc |
| `vendor_boot.img` | 64 MiB | Vendor v4, 2048-byte pages, Komodo development command line, empty PLATFORM ramdisk |
| `vendor_kernel_boot.img` | 64 MiB | Vendor v4, 2048-byte pages, one Komodo DTB and one PLATFORM ramdisk containing the Manjaro loader |
| `dtbo.img` | 16 MiB | DT table v0, 4096-byte pages, one empty MP selector |

| Selection | Komodo | [Akita lab](../../boot/) |
| --- | --- | --- |
| SoC and Linux compatible | Tensor G4, `google,zumapro-komodo` | Tensor G3, `google,zuma-akita` |
| SoC product, major, minor, package | `0x9875`, 0, 0 or 1, FOPLP 0 or IPOP 1 | `0x9865`, 1, 0 or 1, IPOP 1 |
| MP board ID and revision | `0x60806`, `0x10000` | `0x40406`, `0x10000` |
| Stock overlay index in reviewed examples | 34 | 18 |
| Extra splash, Plymouth and cursor arguments | Absent | Present |

[Google lists three XL radio models](https://support.google.com/pixelphone/answer/7158570?hl=en).
The US model is `GGX8B`, Japan uses `GQ57S`, and the remaining regions use
`GZC4K`. A retail model number does not determine the SoC package tuple,
bootloader policy or carrier build. No retail model has a hardware pass here.

Google's [board config](https://android.googlesource.com/device/google/caimito/+/dbd5b36d68bbc9e0d9b0b115aed3b7916e72d86d/komodo/BoardConfig.mk#17)
names Komodo. The [shared board list](https://android.googlesource.com/device/google/caimito/+/dbd5b36d68bbc9e0d9b0b115aed3b7916e72d86d/board-info.txt)
also accepts other products. A family name alone cannot identify the XL.
The [four SoC source variants](https://android.googlesource.com/kernel/devices/google/zumapro/+/915d1f0ccf770fc1d9af1ae5223331c13029d51b/dts/Makefile#10)
are represented by four tuples in one Linux DTB. The production
[MP board selector](https://android.googlesource.com/kernel/devices/google/caimito/+/38a058681d6cefbb95200dc8a5348939773eb9d6/dts/zumapro-komodo-mp.dts#17)
excludes prototype, EVT, DVT and PVT boards. Index 34 is a position in
[one Google overlay list](https://android.googlesource.com/kernel/devices/google/caimito/+/38a058681d6cefbb95200dc8a5348939773eb9d6/constants.bzl#42).
The lab table has only entry zero. Do not use stock indices as board IDs.

## Recovery evidence and limits

[The archive checker](catalog.py) pins all ten Android 17 Komodo rows in
Google's [factory](https://developers.google.cn/android/images?hl=en#komodo)
and [full OTA](https://developers.google.cn/android/ota?hl=en#komodo) tables
as reviewed on 2026-12-27, including distinct June–August Rogers releases.
It compares the entire original outer archive with the exact published hash
without opening any ZIP member. Older builds and unknown suffixes fail closed.
A build ID shared with another Pixel still requires different bytes.

```sh
python3 -B komodo/boot/catalog.py --build CP4A.261205.008.B2 --kind factory "$FACTORY_ZIP"
python3 -B komodo/boot/catalog.py --build CP4A.261205.008.B2 --kind ota "$FULL_OTA_ZIP"
```

A matching hash establishes file identity only. Recovery planning still
requires a current, device-specific inventory of product, hardware revision,
Android build and security patch, slot success and bootability, bootloader
versions on both slots, verified boot state, and compatible recovery media.
Preserve an independent backup. An unknown or older fallback slot is a stop
condition. The documented November test phone reported bootloader
`ripcurrentpro-17.0-16433847` for `CP4A.261105.040.A1`. That observation
cannot determine the bootloader on a different phone or December build.

[Google's warnings](https://developers.google.com/android/images) for the May
2025 Pixel 6 and 8 updates and May 2026 Pixel 10 update do not identify a
rollback floor for Komodo. [AOSP's build configuration](https://android.googlesource.com/device/google/zumapro/+/54b152eac025ecbb00a9b156d57dc45824ac04ae/BoardConfig-common.mk#181)
describes chained boot and init_boot images with test keys. By contrast,
[metadata from a development Komodo](https://github.com/marselnenaj/omarchy-mobile/blob/6aa3136ea51c506711fff29bec686b9525142f43/device/komodo/NOTES.md#L159-L212)
showed direct hashes for all five images, zero rollback indices in boot and
init_boot footers, and different nonzero indices in the two top-level vbmeta
images. The report could not attest the full stock image set. Check the exact
build's authenticated descriptors, locations and [AVB rollback requirements](https://source.android.com/docs/security/features/verifiedboot/avb)
before assessing compatibility. None of the lab code signs, changes slots,
modifies verification or accesses a phone.
