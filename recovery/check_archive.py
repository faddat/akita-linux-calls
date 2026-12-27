#!/usr/bin/env python3
"""Read-only structural checker for the Akita CP4A.261205.008.B2 archives.

This uses only Python's standard library. It never extracts files, runs archive
contents, invokes adb/fastboot, or makes network requests.
"""

from __future__ import annotations

import argparse
import hashlib
import re
import sys
import zipfile
from pathlib import Path
from typing import BinaryIO


BUILD = "CP4A.261205.008.B2"
INCREMENTAL = "16937301"
BOARD = "akita"
BOOTLOADER = "akita-17.0-16433839"
FACTORY_SIZE = 3_987_945_099
OTA_SIZE = 3_154_927_291
OTA_SHA256 = "a909b0144e0b771b14c8c1a37ab070a64d0569ec6bc1bc2dd6802901f6182830"
FACTORY_SHA256 = "004e5f3a726f6f34bda82af28253b55c1ef608423e38d50d556df3731fe0d9da"
FACTORY_PREFIX = "akita-cp4a.261205.008.b2/"
IMAGE_MEMBER = FACTORY_PREFIX + "image-akita-cp4a.261205.008.b2.zip"
OTA_METADATA = "META-INF/com/android/metadata"
OTA_REQUIRED = {
    "payload.bin",
    "payload_properties.txt",
    OTA_METADATA,
    "META-INF/com/android/otacert",
}
IMAGE_REQUIRED = {
    "android-info.txt",
    "boot.img",
    "init_boot.img",
    "dtbo.img",
    "vendor_boot.img",
    "vendor_kernel_boot.img",
    "vbmeta.img",
    "vbmeta_system.img",
    "vbmeta_vendor.img",
    "system.img",
    "vendor.img",
    "product.img",
}
SAFE_METADATA = re.compile(r"[\x20-\x7e\r\n\t]*\Z")


class ArchiveError(ValueError):
    """An archive failed identity or integrity checks."""


def sha256_file(stream: BinaryIO) -> str:
    digest = hashlib.sha256()
    while chunk := stream.read(1024 * 1024):
        digest.update(chunk)
    return digest.hexdigest()


def _check_names(names: list[str]) -> None:
    if len(names) != len(set(names)):
        raise ArchiveError("archive contains duplicate member names")
    for name in names:
        if name.startswith("/") or "\\" in name:
            raise ArchiveError("archive contains an unsafe member name")
        if any(part == ".." for part in name.split("/")):
            raise ArchiveError("archive contains an unsafe member name")


def _read_small_text(archive: zipfile.ZipFile, member: str, limit: int = 32_768) -> str:
    info = archive.getinfo(member)
    if info.file_size > limit:
        raise ArchiveError(f"metadata member is unexpectedly large: {member}")
    try:
        data = archive.read(member)
        text = data.decode("utf-8")
    except (OSError, RuntimeError, UnicodeError, zipfile.BadZipFile) as exc:
        raise ArchiveError(f"could not read metadata member: {member}") from exc
    if not SAFE_METADATA.fullmatch(text):
        raise ArchiveError(f"metadata member has unexpected encoding: {member}")
    return text


def _check_crc(archive: zipfile.ZipFile, description: str) -> None:
    try:
        bad_member = archive.testzip()
    except (OSError, RuntimeError, zipfile.BadZipFile, EOFError) as exc:
        raise ArchiveError(f"{description} ZIP integrity check failed") from exc
    if bad_member is not None:
        raise ArchiveError(f"CRC mismatch in {description} member: {bad_member}")


def _check_ota(archive: zipfile.ZipFile, names: list[str]) -> list[str]:
    missing = sorted(OTA_REQUIRED - set(names))
    if missing:
        raise ArchiveError("OTA archive is missing required members: " + ", ".join(missing))
    metadata = _read_small_text(archive, OTA_METADATA)
    expected_build = f"google/akita/akita:17/{BUILD}/{INCREMENTAL}:user/release-keys"
    if f"post-build={expected_build}" not in metadata:
        raise ArchiveError("OTA metadata does not identify the expected Akita build")
    if "post-build-incremental=" + INCREMENTAL not in metadata:
        raise ArchiveError("OTA metadata has an unexpected incremental build")
    return ["OTA metadata identifies Akita " + BUILD, "payload and signing-certificate members present"]


def _check_factory(archive: zipfile.ZipFile, names: list[str]) -> list[str]:
    if IMAGE_MEMBER not in names:
        raise ArchiveError("factory archive is missing the expected nested Akita image ZIP")
    required_outer = {
        FACTORY_PREFIX + "flash-all.sh",
        FACTORY_PREFIX + "flash-all.bat",
    }
    if not required_outer.issubset(names):
        raise ArchiveError("factory archive is missing expected platform flash scripts")
    if not any(name.startswith(FACTORY_PREFIX + "bootloader-akita-") and name.endswith(".img") for name in names):
        raise ArchiveError("factory archive is missing its Akita bootloader image")
    if not any(name.startswith(FACTORY_PREFIX + "radio-akita-") and name.endswith(".img") for name in names):
        raise ArchiveError("factory archive is missing its Akita radio image")
    try:
        with archive.open(IMAGE_MEMBER) as image_stream:
            with zipfile.ZipFile(image_stream) as image:
                image_names = image.namelist()
                _check_names(image_names)
                missing = sorted(IMAGE_REQUIRED - set(image_names))
                if missing:
                    raise ArchiveError("nested image ZIP is missing required members: " + ", ".join(missing))
                android_info = _read_small_text(image, "android-info.txt")
                if "require board=akita\n" not in android_info:
                    raise ArchiveError("factory metadata does not identify board akita")
                if "require version-bootloader=" + BOOTLOADER + "\n" not in android_info:
                    raise ArchiveError("factory metadata has an unexpected bootloader version")
                _check_crc(image, "nested factory image")
    except ArchiveError:
        raise
    except (OSError, RuntimeError, zipfile.BadZipFile, EOFError) as exc:
        raise ArchiveError("nested factory image ZIP could not be checked") from exc
    return [
        "Factory metadata identifies Akita " + BUILD,
        "boot, init_boot, DTBO, vendor boot, vendor kernel boot, and vbmeta members present",
        "factory bootloader/radio and platform flash scripts present (not executed)",
    ]


def check_archive(path: Path) -> dict[str, object]:
    try:
        size = path.stat().st_size
    except OSError as exc:
        raise ArchiveError("could not stat the selected archive") from exc
    try:
        with path.open("rb") as source:
            digest = sha256_file(source)
        with zipfile.ZipFile(path) as archive:
            names = archive.namelist()
            _check_names(names)
            factory = IMAGE_MEMBER in names
            expected_size = FACTORY_SIZE if factory else OTA_SIZE
            expected_hash = FACTORY_SHA256 if factory else OTA_SHA256
            if size != expected_size:
                raise ArchiveError(f"archive size is {size} bytes; expected {expected_size} for this build")
            if digest != expected_hash:
                raise ArchiveError("archive SHA-256 does not match Google's published checksum for this build")
            findings = _check_factory(archive, names) if factory else _check_ota(archive, names)
            _check_crc(archive, "outer")
    except ArchiveError:
        raise
    except (OSError, RuntimeError, zipfile.BadZipFile, EOFError) as exc:
        raise ArchiveError("selected file is not a readable ZIP archive") from exc
    return {
        "kind": "factory" if factory else "full OTA",
        "size": size,
        "sha256": digest,
        "findings": findings,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path, help="local ZIP archive to inspect")
    args = parser.parse_args(argv)
    try:
        result = check_archive(args.archive)
    except ArchiveError as exc:
        print("BLOCKED: " + str(exc), file=sys.stderr)
        return 1
    print("Archive type: " + str(result["kind"]))
    print("Build: Akita " + BUILD)
    print("Size: " + str(result["size"]) + " bytes")
    print("SHA-256: " + str(result["sha256"]))
    print("Google-published checksum: matched")
    for finding in result["findings"]:  # type: ignore[union-attr]
        print("OK: " + finding)
    print("ZIP member CRC checks passed. No files were extracted or executed.")
    print("This validates archive structure and local bytes only; it says nothing about a phone, boot slot, AVB, or fallback readiness.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
