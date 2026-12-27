#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Audit the kernel handoff in this lab's unsigned Akita package, offline."""

from __future__ import annotations

import argparse
import stat
import struct
import subprocess
import sys
import zlib
from pathlib import Path


# Independent of build.py. Based on a82ee83a's device/akita/device.conf and
# 03014b76's zuma-akita.dts. These are lab profile checks, not generic v4 rules.
VENDOR_ARGS = (
    b"console=tty0 splash plymouth.graphical plymouth.force-scale=1 "
    b"vt.global_cursor_default=0 clk_ignore_unused pd_ignore_unused "
    b"printk.devkmsg=on bootconfig"
)
DT_ARGS = (
    "rdinit=/init reboot=warm panic=10 softlockup_panic=1 nmi_watchdog=panic "
    "sysctl.kernel.panic_on_rcu_stall=1 clk_ignore_unused pd_ignore_unused "
    "mem_sleep_default=s2idle"
).split()
BUILTINS = (
    "ARM64 BLK_DEV_INITRD RD_LZ4 BOOT_CONFIG BINFMT_SCRIPT BINFMT_ELF "
    "DEVTMPFS PROC_FS SYSFS OF_KOBJ CONFIGFS_FS INET USB_DWC3 USB_CONFIGFS_NCM "
    "S3C2410_WATCHDOG SOFTLOCKUP_DETECTOR HARDLOCKUP_DETECTOR "
    "BLK_DEV_LOOP SQUASHFS SQUASHFS_ZSTD SQUASHFS_XATTR TMPFS TMPFS_XATTR OVERLAY_FS"
).split()
LEGACY = b"\x02\x21\x4c\x18"


class Incompatible(ValueError):
    """A specific lab handoff assumption failed."""


def require(ok: bool, message: str) -> None:
    if not ok:
        raise Incompatible(message)


def invoke(args: list[str], data: bytes) -> bytes:
    try:
        return subprocess.run(args, input=data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              timeout=30, check=True).stdout
    except (OSError, subprocess.SubprocessError) as exc:
        raise Incompatible(f"{args[0]} unavailable or unable to read component") from exc


def legacy(data: bytes, name: str) -> None:
    """Check framing without decoding the private vendor_kernel_boot contents."""
    require(data.startswith(LEGACY), f"{name} requires legacy LZ4 for the combined initrd or kernel")
    # Each legacy block decompresses to at most 8 MiB. This profile permits
    # 128 MiB of decoded data and a single frame per input component.
    pos = 4
    for _ in range(16):
        require(pos + 4 <= len(data), f"{name} truncated LZ4 length")
        size, = struct.unpack_from("<I", data, pos)
        pos += 4 + size
        require(size > 0 and pos <= len(data), f"{name} invalid LZ4 block")
        if pos == len(data):
            return
    raise Incompatible(f"{name} exceeds lab LZ4 block limit")


def kernel_config(image: bytes) -> bool:
    require(len(image) >= 64 and image[56:60] == b"ARM\x64", "expected arm64 Image")
    offset, size, flags = struct.unpack_from("<3Q", image, 8)
    require(offset == 0 and size >= len(image) and flags & 7 == 2,
            "unexpected arm64 Image extent, offset, byte order or page size")
    start = image.find(b"IKCFG_ST\x1f\x8b")
    end = image.find(b"IKCFG_ED", start + 8)
    require(start >= 0 and end > start, "missing embedded kernel config")
    reader = zlib.decompressobj(16 + zlib.MAX_WBITS)
    try:
        config = reader.decompress(image[start + 8:end], 2 << 20).decode("ascii")
    except (zlib.error, UnicodeDecodeError) as exc:
        raise Incompatible("invalid embedded kernel config") from exc
    require(reader.eof and not reader.unused_data, "incomplete or oversized kernel config")
    lines = set(config.splitlines())
    for option in BUILTINS:
        require(f"CONFIG_{option}=y" in lines, f"CONFIG_{option} must be built in")
    for option in ("INITRAMFS_FORCE", "CMDLINE_FORCE", "SCSI_UFSHCD", "SCSI_UFS_EXYNOS"):
        require(lines.isdisjoint({f"CONFIG_{option}=y", f"CONFIG_{option}=m"}),
                f"unexpected CONFIG_{option} in RAM lab")
    return "CONFIG_NULL_TTY=y" in lines


def device_tree(dtb: bytes) -> None:
    require(40 <= len(dtb) <= 2 << 20 and struct.unpack_from(">II", dtb) == (0xd00dfeed, len(dtb)),
            "expected a single arm64 DTB")
    strings = invoke(["fdtget", "-t", "s", "-", "/", "compatible", "/chosen", "bootargs"], dtb)
    rows = strings.splitlines()
    require(len(rows) == 2 and rows[0] == b"google,zuma-akita google,zuma", "Akita bootargs or board mismatch")
    args = rows[1].split()
    for setting in DT_ARGS:
        key = setting.encode().split(b"=")[0]
        require([arg for arg in args if arg.split(b"=")[0] == key] == [setting.encode()],
                f"missing or conflicting DT bootarg {setting}")
    require(not any(arg in (b"--", b"noinitrd") or arg.startswith((b"init=", b"mem=", b"initrd="))
                    for arg in args), "DT overrides the expected initrd or memory handoff")
    reg = invoke(["fdtget", "-t", "x", "-", "/memory@80000000", "reg"], dtb)
    require(reg.split() == [b"0", b"80000000", b"80000000"], "unexpected initial Akita RAM bank")
    chosen = invoke(["fdtget", "-p", "-", "/chosen"], dtb)
    require({b"linux,initrd-start", b"linux,initrd-end"}.isdisjoint(chosen.split()),
            "initrd addresses belong to the runtime handoff")


def aligned(value: int, page: int) -> int:
    return (value + page - 1) // page * page


def android(data: bytes, *, init: bool) -> bytes:
    require(len(data) >= 4096 and data[:8] == b"ANDROID!", "missing Android boot header")
    kernel, ramdisk, os_version, header = struct.unpack_from("<4I", data, 8)
    require(header == 1584 and struct.unpack_from("<I", data, 40) == (4,) and
            not any(data[24:40] + data[44:1584]), "unexpected Android v4 header, cmdline or signature")
    require((kernel == 0 and ramdisk > 0 and os_version != 0) if init else
            (kernel > 0 and ramdisk == 0 and os_version == 0), "Android v4 payload placement mismatch")
    size = kernel + ramdisk
    require(len(data) == 4096 + aligned(size, 4096), "unexpected Android v4 section length")
    return data[4096:4096 + size]


def vendor(data: bytes, *, sidecar: bool) -> tuple[bytes, bytes]:
    require(len(data) >= 4096 and data[:8] == b"VNDRBOOT" and
            struct.unpack_from("<II", data, 8) == (4, 2048), "expected vendor v4 and 2048-byte pages")
    require(data[28:2076].rstrip(b"\0") == (b"" if sidecar else VENDOR_ARGS),
            "unexpected vendor command line or bootconfig placement")
    size, = struct.unpack_from("<I", data, 24)
    header, dtb_size = struct.unpack_from("<II", data, 2096)
    require(header == 2128 and size > 0 and bool(dtb_size) == sidecar, "wrong vendor DTB placement")
    require(struct.unpack_from("<4I", data, 2112) == (108, 1, 108, 0),
            "unexpected vendor table geometry or static bootconfig")
    tree = 4096 + aligned(size, 2048)
    table = tree + aligned(dtb_size, 2048)
    require(len(data) == table + 2048, "unexpected vendor section length")
    require(data[table:table + 108] == struct.pack("<III96x", size, 0, 1),
            "expected one unnamed PLATFORM ramdisk covering the vendor payload")
    return data[4096:4096 + size], data[tree:tree + dtb_size]


def audit(package: Path) -> bool:
    def read(name: str) -> bytes:
        path = package / (name + ".img")
        info = path.lstat()
        require(stat.S_ISREG(info.st_mode) and 0 < info.st_size <= 64 << 20,
                f"expected a bounded regular {name} image")
        return path.read_bytes()

    compressed = android(read("boot"), init=False)
    legacy(compressed, "kernel")
    null_tty = kernel_config(invoke(["lz4", "-q", "-d", "-c"], compressed))
    payload, dtb = vendor(read("vendor_kernel_boot"), sidecar=True)
    device_tree(dtb)
    legacy(payload, "vendor_kernel_boot")
    empty, _ = vendor(read("vendor_boot"), sidecar=False)
    generic = android(read("init_boot"), init=True)
    legacy(empty, "vendor_boot")
    legacy(generic, "init_boot")
    require(empty == generic, "ramdisk placeholders differ")
    raw = invoke(["lz4", "-q", "-d", "-c"], generic)
    require(raw.startswith(b"070701") and raw[54:62] == b"00000000" and
            raw[94:102].lower() == b"0000000b" and raw[110:121] == b"TRAILER!!!\0" and
            len(raw) >= 124 and not any(raw[121:]), "generic ramdisk must be empty")
    return null_tty


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path)
    args = parser.parse_args()
    try:
        null_tty = audit(args.package)
    except Incompatible as exc:
        print(f"Akita handoff check failed. {exc}", file=sys.stderr)
        return 1
    except OSError:
        print("Unable to read the unsigned test package.", file=sys.stderr)
        return 1
    if not null_tty:
        print("CONFIG_NULL_TTY is absent. PID 1 and services must tolerate an unavailable console.")
    print("Static Akita handoff checks passed. Bootloader acceptance and hardware remain untested.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
