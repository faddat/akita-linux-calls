#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Preflight an offline akita Android-v4 image package; never access a phone."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import stat
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build as packager


EXPECTED = {
    "boot.img": ("ANDROID!", "boot-v4", 0x4000000),
    "init_boot.img": ("ANDROID!", "boot-v4", 0x800000),
    "vendor_boot.img": ("VNDRBOOT", "vendor-v4", 0x4000000),
    "vendor_kernel_boot.img": ("VNDRBOOT", "vendor-v4", 0x4000000),
    "dtbo.img": (None, "dtbo", 0x1000000),
}
DT_TABLE_MAGIC = 0xD7B7AB1E


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def unpack(unpacker: Path, image: Path, out: Path) -> str:
    result = subprocess.run(
        [sys.executable, str(unpacker), "--boot_img", str(image), "--out", str(out)],
        check=True,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    return result.stdout


def section_entries(directory: Path) -> set[str]:
    if not directory.is_dir():
        return set()
    return {path.name for path in directory.iterdir()}


def record_matches(path: Path, record: object) -> bool:
    if not isinstance(record, dict):
        return False
    return record.get("size") == path.stat().st_size and record.get("sha256") == sha256(path)


def decompressed_digest(path: Path, lz4: str) -> tuple[int, str]:
    h = hashlib.sha256()
    size = 0
    with tempfile.TemporaryFile() as raw:
        subprocess.run([lz4, "-d", "-c", str(path)], check=True, stdout=raw)
        raw.seek(0)
        for block in iter(lambda: raw.read(1024 * 1024), b""):
            h.update(block)
            size += len(block)
    return size, h.hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path, help="output directory from build.py")
    parser.add_argument("--unpack-bootimg", required=True, type=Path, help="AOSP unpack_bootimg.py from the same mkbootimg checkout")
    parser.add_argument("--dtc", default="dtc", help="dtc executable for the DTBO payload check")
    parser.add_argument("--lz4", default="lz4", help="lz4 executable for the kernel payload check")
    args = parser.parse_args()
    package = args.package.resolve()
    manifest_path = package / "MANIFEST.json"
    if not manifest_path.is_file():
        parser.error(f"missing manifest: {manifest_path}")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        parser.error(f"cannot read manifest: {exc}")
    if manifest.get("format") != "akita-android-v4-package-v1" or manifest.get("device") != "akita":
        parser.error("manifest is not an akita Android-v4 package")
    if manifest.get("ram_only") is not False:
        parser.error("manifest must not claim RAM-only support")
    if not args.unpack_bootimg.is_file():
        parser.error("unpack_bootimg.py is not a file")
    if not package.is_dir():
        parser.error("package is not a directory")
    if stat.S_IMODE(package.parent.stat().st_mode) & 0o077:
        parser.error("package parent must be private to protect initramfs contents")

    errors: list[str] = []
    expected_files = set(EXPECTED) | {"MANIFEST.json"}
    actual_entries = {path.name for path in package.iterdir()}
    if actual_entries != expected_files:
        errors.append(f"package entries differ from expected: {sorted(actual_entries ^ expected_files)}")
    for name, (magic, kind, limit) in EXPECTED.items():
        path = package / name
        record = manifest.get("images", {}).get(name, {})
        if not path.is_file():
            errors.append(f"missing {name}")
            continue
        size = path.stat().st_size
        if size > limit:
            errors.append(f"{name} exceeds {limit:#x} byte partition limit")
        if record.get("size") != size or record.get("sha256") != sha256(path):
            errors.append(f"{name} does not match MANIFEST.json")
        with path.open("rb") as image:
            head = image.read(48)
        if magic and head[:8] != magic.encode("ascii"):
            errors.append(f"{name} has the wrong image magic")
        if kind == "boot-v4" and (len(head) < 44 or struct.unpack_from("<I", head, 40)[0] != 4):
            errors.append(f"{name} is not Android boot header v4")
        if kind == "vendor-v4" and (len(head) < 12 or struct.unpack_from("<I", head, 8)[0] != 4):
            errors.append(f"{name} is not vendor boot header v4")

    dtbo_path = package / "dtbo.img"
    if dtbo_path.is_file():
        with dtbo_path.open("rb") as f:
            header = f.read(32)
            if len(header) != 32:
                errors.append("dtbo.img has a truncated table header")
            else:
                magic, total_size, header_size, entry_size, entry_count, entries_offset, page_size, version = struct.unpack(">8I", header)
                if magic != DT_TABLE_MAGIC or total_size > dtbo_path.stat().st_size or header_size != 32:
                    errors.append("dtbo.img has an invalid DT table header")
                elif entry_count != 1 or entry_size != 32 or entries_offset + entry_size > total_size or page_size != 4096 or version != 0:
                    errors.append("dtbo.img does not have exactly one complete entry")
                else:
                    f.seek(entries_offset)
                    entry = f.read(entry_size)
                    if len(entry) != entry_size:
                        errors.append("dtbo.img has a truncated entry")
                    else:
                        _dt_size, _dt_offset, board_id, board_rev = struct.unpack_from(">4I", entry)
                        if board_id != 0x40406 or board_rev != 0x10000:
                            errors.append("dtbo.img entry does not match akita MP board ID/revision")
                        if _dt_size == 0 or _dt_offset + _dt_size > total_size:
                            errors.append("dtbo.img entry has an invalid overlay size or offset")

    if errors:
        for error in errors:
            print(f"ERROR: {error}", file=sys.stderr)
        return 1

    if errors:
        for error in errors:
            print(f"ERROR: {error}", file=sys.stderr)
        return 1

    with tempfile.TemporaryDirectory(prefix="akita-v4-verify-", dir=package.parent) as scratch:
        tmp = Path(scratch)
        try:
            boot_text = unpack(args.unpack_bootimg.resolve(), package / "boot.img", tmp / "boot")
            init_text = unpack(args.unpack_bootimg.resolve(), package / "init_boot.img", tmp / "init_boot")
            vendor_text = unpack(args.unpack_bootimg.resolve(), package / "vendor_boot.img", tmp / "vendor_boot")
            vk_text = unpack(args.unpack_bootimg.resolve(), package / "vendor_kernel_boot.img", tmp / "vendor_kernel_boot")
        except (OSError, subprocess.CalledProcessError) as exc:
            print(f"ERROR: AOSP unpack failed: {exc}", file=sys.stderr)
            return 1
        if "boot image header version: 4" not in boot_text:
            errors.append("AOSP unpacker did not identify boot.img as header v4")
        if "boot image header version: 4" not in init_text:
            errors.append("AOSP unpacker did not identify init_boot.img as header v4")
        if "vendor boot image header version: 4" not in vendor_text:
            errors.append("AOSP unpacker did not identify vendor_boot.img as header v4")
        if "vendor boot image header version: 4" not in vk_text:
            errors.append("AOSP unpacker did not identify vendor_kernel_boot.img as header v4")
        expected_sections = {
            # AOSP unpack_bootimg emits zero-byte ramdisk/bootconfig files
            # and a vendor-ramdisk-by-name index alongside real payloads.
            "boot": {"kernel", "ramdisk"},
            "init_boot": {"kernel", "ramdisk"},
            "vendor_boot": {"bootconfig", "vendor-ramdisk-by-name", "vendor_ramdisk00"},
            "vendor_kernel_boot": {"bootconfig", "dtb", "vendor-ramdisk-by-name", "vendor_ramdisk00"},
        }
        for image_name, sections in expected_sections.items():
            section_dir = tmp / image_name
            extracted = section_entries(section_dir)
            if extracted != sections:
                errors.append(f"{image_name}.img sections are {sorted(extracted)}, expected {sorted(sections)}")
            empty_names = {"ramdisk"} if image_name == "boot" else {"bootconfig"}
            for empty_name in empty_names:
                empty_path = section_dir / empty_name
                if empty_path.exists() and (not empty_path.is_file() or empty_path.stat().st_size != 0):
                    errors.append(f"{image_name}.img has unexpected nonempty {empty_name} section")
            index_dir = section_dir / "vendor-ramdisk-by-name"
            if index_dir.exists():
                links = {p.name: os.readlink(p) for p in index_dir.iterdir() if p.is_symlink()}
                if links != {"ramdisk_": "../vendor_ramdisk00"} or len(links) != len(list(index_dir.iterdir())):
                    errors.append(f"{image_name}.img has an unexpected vendor ramdisk index")

        dtb = tmp / "vendor_kernel_boot" / "dtb"
        initramfs = tmp / "vendor_kernel_boot" / "vendor_ramdisk00"
        boot_kernel = tmp / "boot" / "kernel"
        empty_ramdisk = manifest.get("empty_ramdisk", {})
        normalized = manifest.get("normalized_kernel", {})
        inputs = manifest.get("inputs", {})
        dtb_input = inputs.get("dtb", {}) if isinstance(inputs, dict) else {}
        initramfs_input = inputs.get("initramfs", {}) if isinstance(inputs, dict) else {}

        checks = (
            ("vendor_kernel_boot DTB", dtb, dtb_input),
            ("vendor_kernel_boot initramfs", initramfs, initramfs_input),
            ("init_boot empty ramdisk", tmp / "init_boot" / "ramdisk", empty_ramdisk),
            ("vendor_boot empty ramdisk", tmp / "vendor_boot" / "vendor_ramdisk00", empty_ramdisk),
        )
        for label, extracted, expected in checks:
            if not extracted.is_file() or not record_matches(extracted, expected):
                errors.append(f"unpacked {label} does not match its manifest input")

        for path in (tmp / "vendor_boot" / "vendor_ramdisk00", initramfs, tmp / "init_boot" / "ramdisk"):
            try:
                packager.require_legacy_lz4(path)
                if path == initramfs:
                    packager.check_cpio_newc(path, args.lz4)
                else:
                    trailer = packager.newc_empty()
                    if decompressed_digest(path, args.lz4) != (len(trailer), hashlib.sha256(trailer).hexdigest()):
                        errors.append(f"{path.parent.name} must contain only an empty newc archive")
            except (OSError, ValueError, subprocess.CalledProcessError) as exc:
                errors.append(f"invalid {path.parent.name} ramdisk: {exc}")

        if not boot_kernel.is_file() or not isinstance(normalized, dict):
            errors.append("boot.img kernel or normalized-kernel manifest record is missing")
        else:
            source_kernel = inputs.get("kernel", {}) if isinstance(inputs, dict) else {}
            if not isinstance(source_kernel, dict) or normalized.get("source_size") != source_kernel.get("size") or normalized.get("source_sha256") != source_kernel.get("sha256"):
                errors.append("normalized kernel source record does not match the manifest input kernel")
            if not record_matches(boot_kernel, {
                "size": normalized.get("legacy_lz4_size"),
                "sha256": normalized.get("legacy_lz4_sha256"),
            }):
                errors.append("unpacked boot kernel does not match normalized legacy-LZ4 kernel record")
            try:
                unpacked_size, unpacked_hash = decompressed_digest(boot_kernel, args.lz4)
                if unpacked_size != normalized.get("uncompressed_size") or unpacked_hash != normalized.get("uncompressed_sha256"):
                    errors.append("unpacked boot kernel does not match the manifest's uncompressed kernel record")
            except (OSError, subprocess.CalledProcessError) as exc:
                errors.append(f"unpacked boot kernel is not a valid LZ4 stream: {exc}")

        dtbo_path = tmp / "akita-overlay.dtbo"
        try:
            with (package / "dtbo.img").open("rb") as f:
                f.seek(_dt_offset)
                dtbo_path.write_bytes(f.read(_dt_size))
            dts_path = tmp / "akita-overlay.dts"
            subprocess.run([args.dtc, "-q", "-I", "dtb", "-O", "dts", "-o", str(dts_path), str(dtbo_path)], check=True)
            packager.check_safe_overlay_source(dts_path.read_text(encoding="utf-8"), "dtbo.img payload")
        except (OSError, subprocess.CalledProcessError, UnicodeDecodeError, ValueError) as exc:
            errors.append(f"dtbo.img payload is not the reviewed empty overlay: {exc}")

    if errors:
        for error in errors:
            print(f"ERROR: {error}", file=sys.stderr)
        return 1
    print("Validated Android-v4 structure, component placement, manifest hashes, and partition size ceilings.")
    print("No phone was contacted. This result does not establish fastboot boot compatibility or AVB/installability.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
