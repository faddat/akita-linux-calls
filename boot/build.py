#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Package user-supplied akita inputs as Android v4 boot partition images.

This is an offline image packager. It does not contain or invoke fastboot,
adb, partition writers, AVB signing, or a phone-side installer.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import posixpath
import re
import shutil
import stat
import stat as statmod
import subprocess
import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parent
OVERLAY = ROOT / "akita-m1-overlay.dts"
VENDOR_CMDLINE = (
    "console=tty0 splash plymouth.graphical plymouth.force-scale=1 "
    "vt.global_cursor_default=0 clk_ignore_unused pd_ignore_unused "
    "printk.devkmsg=on bootconfig"
)
LIMITS = {
    "boot.img": 0x4000000,
    "init_boot.img": 0x800000,
    "vendor_boot.img": 0x4000000,
    "vendor_kernel_boot.img": 0x4000000,
    "dtbo.img": 0x1000000,
}


def run(argv: list[str], *, stdout=None) -> None:
    subprocess.run(argv, check=True, stdout=stdout)


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def newc_empty() -> bytes:
    # A valid empty newc archive containing only its required trailer entry.
    name = b"TRAILER!!!\0"
    fields = [0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0, len(name), 0]
    header = b"070701" + b"".join(f"{value:08x}".encode("ascii") for value in fields)
    record = header + name
    return record + b"\0" * ((-len(record)) % 4)


def require_legacy_lz4(path: Path) -> None:
    # Linux's initramfs LZ4 reader expects the legacy frame, not the newer
    # LZ4 frame format that the command-line compressor emits by default.
    with path.open("rb") as stream:
        if stream.read(4) != bytes.fromhex("02214c18"):
            raise ValueError(f"{path} must use a legacy LZ4 frame (lz4 -l)")


def write_empty_ramdisk(path: Path, lz4: str) -> None:
    # All ramdisks must use the same encoding when passed as one initrd.
    with path.open("xb") as out:
        subprocess.run([lz4, "-l", "-9", "-q", "-c"], input=newc_empty(), stdout=out, check=True)
    require_legacy_lz4(path)


def archive_path(name: str) -> str:
    """Normalize a newc path while rejecting attempts to escape rootfs."""
    parts: list[str] = []
    for part in name.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            if not parts:
                raise ValueError("initramfs contains a path escaping its root")
            parts.pop()
        else:
            parts.append(part)
    return "/" + "/".join(parts)


def cpio_entries(path: Path, lz4: str) -> dict[str, dict[str, object]]:
    """Read newc metadata and symlink targets without exposing file contents."""
    entries: dict[str, dict[str, object]] = {}
    with tempfile.TemporaryFile() as raw:
        run([lz4, "-d", "-c", str(path)], stdout=raw)
        raw.seek(0)
        while True:
            header = raw.read(110)
            if not header:
                break
            if len(header) < 110:
                if not any(header + raw.read()):
                    break
                raise ValueError(f"{path} has a truncated newc header")
            if header[:6] not in (b"070701", b"070702"):
                if not any(header + raw.read()):
                    break
                raise ValueError(f"{path} is not an LZ4-compressed newc cpio archive")
            try:
                fields = [int(header[6 + 8 * i : 14 + 8 * i], 16) for i in range(13)]
            except ValueError as exc:
                raise ValueError(f"{path} has an invalid newc header") from exc
            mode, link_count, file_size, name_size = fields[1], fields[4], fields[6], fields[11]
            if name_size < 1:
                raise ValueError(f"{path} has a zero-length cpio name")
            name = raw.read(name_size)
            if len(name) != name_size or not name.endswith(b"\0"):
                raise ValueError(f"{path} has a truncated cpio name")
            name = name[:-1].decode("utf-8", "strict")
            raw.seek((-raw.tell()) % 4, os.SEEK_CUR)
            if name == "TRAILER!!!":
                continue
            normalized = archive_path(name)
            symlink_target = None
            if statmod.S_ISLNK(mode):
                target = raw.read(file_size)
                if len(target) != file_size:
                    raise ValueError(f"{path} has a truncated symlink target")
                symlink_target = target.decode("utf-8", "strict")
            else:
                raw.seek(file_size, os.SEEK_CUR)
            raw.seek((-raw.tell()) % 4, os.SEEK_CUR)
            entries[normalized] = {
                "mode": mode,
                "nlink": link_count,
                "size": file_size,
                "hardlink": (fields[8], fields[9], fields[0]),
                "symlink_target": symlink_target,
            }
    return entries


def safe_link_target(current: str, target: str) -> str:
    if target.startswith("/"):
        base: list[str] = []
    else:
        base = [part for part in posixpath.dirname(current).split("/") if part]
    for part in target.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            if not base:
                raise ValueError("/init symlink escapes the initramfs root")
            base.pop()
        else:
            base.append(part)
    return "/" + "/".join(base)


def check_cpio_newc(path: Path, lz4: str) -> None:
    """Require /init to resolve to a nonempty executable regular file.

    A symlink at /init is accepted only if it resolves within the archive to
    an executable regular file. An archive containing only /sbin/init is not
    enough because the configured first process is /init.
    """
    require_legacy_lz4(path)
    entries = cpio_entries(path, lz4)
    current = "/init"
    visited: set[str] = set()
    for _ in range(40):
        if current in visited:
            raise ValueError("/init has a symlink loop")
        visited.add(current)
        entry = entries.get(current)
        if entry is None:
            raise ValueError(f"{path} does not contain an /init entry or symlink target")
        mode = int(entry["mode"])
        if statmod.S_ISREG(mode):
            if not (mode & 0o111):
                raise ValueError(f"{path} /init resolves to a non-executable regular file")
            size = int(entry["size"])
            if size == 0:
                group = entry["hardlink"]
                size = max((int(other["size"]) for other in entries.values() if other["hardlink"] == group), default=0)
            if size == 0:
                raise ValueError(f"{path} /init resolves to an empty regular file")
            return
        if not statmod.S_ISLNK(mode):
            raise ValueError(f"{path} /init does not resolve to a regular file")
        target = entry["symlink_target"]
        if not isinstance(target, str) or not target:
            raise ValueError(f"{path} /init is a dangling or empty symlink")
        current = safe_link_target(current, target)
    raise ValueError(f"{path} /init has too many symlink hops")


def check_kernel(path: Path, lz4: str) -> None:
    """Require a Linux arm64 Image, compressed or uncompressed."""
    with tempfile.TemporaryFile() as raw:
        if path.suffix == ".lz4":
            run([lz4, "-d", "-c", str(path)], stdout=raw)
        else:
            with path.open("rb") as source:
                shutil.copyfileobj(source, raw)
        raw.seek(0x38)
        if raw.read(4) != b"ARM\x64":
            raise ValueError(f"{path} does not have the arm64 Linux Image magic")


def check_dtb(path: Path) -> None:
    with path.open("rb") as f:
        if f.read(4) != b"\xd0\x0d\xfe\xed":
            raise ValueError(f"{path} is not a flattened device tree")


def node_body(source: str, name: str) -> str | None:
    match = re.search(rf"(?m)^\s*{re.escape(name)}\s*\{{", source)
    if match is None:
        return None
    start = match.end()
    depth = 1
    for index in range(start, len(source)):
        if source[index] == "{":
            depth += 1
        elif source[index] == "}":
            depth -= 1
            if depth == 0:
                return source[start:index]
    return None


def check_akita_selector(path: Path, dtc: str, scratch: Path) -> None:
    """Check the two B0/B1 IPOP selectors in the akita base DTB."""
    dts = scratch / "input.dts"
    run([dtc, "-q", "-I", "dtb", "-O", "dts", "-o", str(dts), str(path)])
    source = dts.read_text(encoding="utf-8")
    selector_body = node_body(source, "soc_compatible")
    if selector_body is None:
        raise ValueError(f"{path} is missing /soc_compatible")
    root_body = node_body(source, "/")
    if root_body is None:
        raise ValueError(f"{path} is missing its root node")
    compatible = re.search(r'\bcompatible\s*=\s*"([^"]+)"\s*,\s*"([^"]+)"\s*;', root_body)
    if compatible is None or compatible.groups() != ("google,zuma-akita", "google,zuma"):
        raise ValueError(f"{path} root compatible must be exactly google,zuma-akita, google,zuma")
    children = re.findall(r"^\s*([A-Za-z0-9_]+)\s*\{", selector_body, re.M)
    if sorted(children) != ["B0_IPOP", "B1_IPOP"]:
        raise ValueError(f"{path} must have exactly B0_IPOP and B1_IPOP under /soc_compatible")
    for label, major, minor in (("B0_IPOP", 1, 0), ("B1_IPOP", 1, 1)):
        body = node_body(selector_body, label)
        if body is None:
            raise ValueError(f"{path} is missing /soc_compatible/{label}")
        properties = {"product_id": 0x9865, "major": major, "minor": minor, "pkg_mode": 1}
        for prop, expected in properties.items():
            match = re.search(rf"\b{prop}\s*=\s*<\s*(0x[0-9a-fA-F]+|[0-9]+)\s*>\s*;", body)
            if match is None:
                raise ValueError(f"{path} is missing {label}.{prop}")
            token = match.group(1)
            actual = int(token, 16 if token.lower().startswith("0x") else 10)
            if actual != expected:
                raise ValueError(f"{path} has the wrong {label}.{prop}; expected {expected}, got {actual}")


def check_safe_overlay_source(source: str, label: str) -> None:
    """Accept only the empty akita MP overlay; no device-tree mutations."""
    source = re.sub(r"/\*.*?\*/", "", source, flags=re.S)
    source = re.sub(r"//[^\n]*", "", source)
    compact = re.sub(r"\s+", "", source)
    source_form = '/dts-v1/;/plugin/;/{board_id=<0x40406>;board_rev=<0x10000>;fragment@0{target-path="/";__overlay__{};};};'
    compiled_form = '/dts-v1/;/{board_id=<0x40406>;board_rev=<0x10000>;fragment@0{target-path="/";__overlay__{};};};'
    if compact not in (source_form, compiled_form):
        raise ValueError(f"{label} is not the reviewed empty akita MP overlay")


def check_safe_overlay(path: Path) -> None:
    check_safe_overlay_source(path.read_text(encoding="utf-8"), str(path))


def tool_version(command: list[str]) -> str:
    result = subprocess.run(command, check=True, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    return result.stdout.strip().splitlines()[0] if result.stdout.strip() else "unknown"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kernel", required=True, type=Path, help="arm64 Linux Image or Image.lz4")
    parser.add_argument("--initramfs", required=True, type=Path, help="legacy LZ4-compressed newc cpio containing /init")
    parser.add_argument("--dtb", required=True, type=Path, help="akita DTB with the zuma SOC-compatible selector")
    parser.add_argument("--out", required=True, type=Path, help="new output directory; existing paths are refused")
    parser.add_argument("--mkbootimg", required=True, type=Path, help="AOSP mkbootimg.py")
    parser.add_argument("--mkdtboimg", required=True, type=Path, help="AOSP mkdtboimg.py")
    parser.add_argument("--dtc", default="dtc", help="dtc executable")
    parser.add_argument("--lz4", default="lz4", help="lz4 executable")
    parser.add_argument("--os-version", default="17.0.0", help="Android boot header OS version metadata")
    parser.add_argument("--os-patch-level", default="2026-12", help="Android boot header patch-level metadata")
    args = parser.parse_args()

    inputs = {"kernel": args.kernel.resolve(), "initramfs": args.initramfs.resolve(), "dtb": args.dtb.resolve()}
    for label, path in inputs.items():
        if not path.is_file():
            parser.error(f"{label} input is not a file: {path}")
    if not args.mkbootimg.is_file() or not args.mkdtboimg.is_file():
        parser.error("mkbootimg and mkdtboimg must name existing AOSP scripts")
    mkbootimg_helper = args.mkbootimg.parent / "gki" / "generate_gki_certificate.py"
    if not mkbootimg_helper.is_file():
        parser.error("mkbootimg.py requires its sibling gki/generate_gki_certificate.py")
    if not OVERLAY.is_file():
        parser.error(f"missing overlay source: {OVERLAY}")
    out = args.out.expanduser().resolve()
    repository = ROOT.parent.resolve()
    if out == repository or repository in out.parents:
        parser.error("refusing to place generated images inside the publishable source repository")
    if out.exists():
        parser.error(f"output already exists; choose a new path: {out}")
    if not out.parent.is_dir():
        parser.error("output parent must already exist and be private (mode 0700 recommended)")
    if stat.S_IMODE(out.parent.stat().st_mode) & 0o077:
        parser.error(f"output parent is accessible by group or other users; use a private directory: {out.parent}")

    out.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{out.name}.", dir=out.parent))
    try:
        check_kernel(inputs["kernel"], args.lz4)
        check_cpio_newc(inputs["initramfs"], args.lz4)
        check_dtb(inputs["dtb"])
        check_akita_selector(inputs["dtb"], args.dtc, staging)
        check_safe_overlay(OVERLAY)
        kernel_lz4 = staging / "Image.lz4"
        kernel_raw = staging / "Image.uncompressed"
        if inputs["kernel"].suffix == ".lz4":
            with kernel_raw.open("wb") as raw:
                run([args.lz4, "-d", "-c", str(inputs["kernel"])], stdout=raw)
        else:
            shutil.copyfile(inputs["kernel"], kernel_raw)
        # Always emit the legacy LZ4 frame used by Omamobile's android-v4
        # kernel path. Inputs using modern LZ4 frames are accepted and
        # normalized to the loader-compatible legacy frame here.
        run([args.lz4, "-l", "-9", "-f", "-q", str(kernel_raw), str(kernel_lz4)])
        normalized_kernel = {
            "input_format": "lz4" if inputs["kernel"].suffix == ".lz4" else "Image",
            "source_size": inputs["kernel"].stat().st_size,
            "source_sha256": sha256(inputs["kernel"]),
            "uncompressed_size": kernel_raw.stat().st_size,
            "uncompressed_sha256": sha256(kernel_raw),
            "legacy_lz4_size": kernel_lz4.stat().st_size,
            "legacy_lz4_sha256": sha256(kernel_lz4),
        }
        kernel_raw.unlink()

        empty_cpio = staging / "empty.cpio.lz4"
        write_empty_ramdisk(empty_cpio, args.lz4)
        empty_ramdisk = {"size": empty_cpio.stat().st_size, "sha256": sha256(empty_cpio)}
        overlay_dtb = staging / "akita-m1-overlay.dtbo"
        run([args.dtc, "-q", "-@", "-I", "dts", "-O", "dtb", "-o", str(overlay_dtb), str(OVERLAY)])

        # Match Omamobile's akita Android-v4 partition layout. This is a set
        # for slot-image inspection; no AVB footer or vbmeta is synthesized.
        run([sys.executable, str(args.mkbootimg), "--header_version", "4", "--kernel", str(kernel_lz4), "--cmdline", "", "--output", str(staging / "boot.img")])
        run([sys.executable, str(args.mkbootimg), "--header_version", "4", "--ramdisk", str(empty_cpio), "--os_version", args.os_version, "--os_patch_level", args.os_patch_level, "--output", str(staging / "init_boot.img")])
        run([sys.executable, str(args.mkbootimg), "--header_version", "4", "--pagesize", "0x800", "--vendor_cmdline", VENDOR_CMDLINE, "--ramdisk_type", "1", "--ramdisk_name", "", "--vendor_ramdisk_fragment", str(empty_cpio), "--vendor_boot", str(staging / "vendor_boot.img")])
        run([sys.executable, str(args.mkbootimg), "--header_version", "4", "--pagesize", "0x800", "--vendor_cmdline", "", "--dtb", str(inputs["dtb"]), "--ramdisk_type", "1", "--ramdisk_name", "", "--vendor_ramdisk_fragment", str(inputs["initramfs"]), "--vendor_boot", str(staging / "vendor_kernel_boot.img")])
        run([sys.executable, str(args.mkdtboimg), "create", str(staging / "dtbo.img"), "--page_size=4096", "--id=0x40406", "--rev=0x10000", str(overlay_dtb)])

        for temporary in (kernel_lz4, empty_cpio, overlay_dtb, staging / "input.dts"):
            temporary.unlink(missing_ok=True)

        images = {}
        for name, limit in LIMITS.items():
            path = staging / name
            size = path.stat().st_size
            images[name] = {"size": size, "sha256": sha256(path), "partition_limit": limit, "fits_partition": size <= limit}
        if not all(item["fits_partition"] for item in images.values()):
            too_large = [name for name, item in images.items() if not item["fits_partition"]]
            raise ValueError("images exceed known akita partition limits: " + ", ".join(too_large))

        manifest = {
            "format": "akita-android-v4-package-v1",
            "device": "akita",
            "bootloader": "Google Pixel 8a (akita), unlocked; hardware acceptance not tested",
            "layout": ["boot", "init_boot", "vendor_boot", "vendor_kernel_boot", "dtbo"],
            "avb": "No AVB footer or vbmeta generated. Do not treat this package as installable.",
            "ram_only": False,
            "ram_only_status": "Not established: Android v4 boot.img has no DTB field; akita fastboot-boot handling of custom vendor sidecars is unverified.",
            "metadata": {"os_version": args.os_version, "os_patch_level": args.os_patch_level, "kernel_compression": "LZ4 legacy frame", "ramdisk_compression": "LZ4 legacy frame", "vendor_pagesize": "0x800", "dtbo_board_id": "0x40406", "dtbo_board_rev": "0x10000"},
            "inputs": {key: {"filename": path.name, "size": path.stat().st_size, "sha256": sha256(path)} for key, path in inputs.items()},
            "normalized_kernel": normalized_kernel,
            "empty_ramdisk": empty_ramdisk,
            "packaging_sources": {"overlay": {"filename": OVERLAY.name, "sha256": sha256(OVERLAY)}},
            "tool_versions": {"python": sys.version.split()[0], "dtc": tool_version([args.dtc, "--version"]), "lz4": tool_version([args.lz4, "--version"]), "mkbootimg_sha256": sha256(args.mkbootimg.resolve()), "mkbootimg_gki_helper_sha256": sha256(mkbootimg_helper.resolve()), "mkdtboimg_sha256": sha256(args.mkdtboimg.resolve()), "toolchain_lock_sha256": sha256(ROOT / "toolchain.lock.json")},
            "images": images,
            "provenance": {
                "packaging_layout": "Omamobile bin/omamobile cmd_images, android-v4 path",
                "upstream_repository": "https://github.com/omamobile/omamobile",
                "upstream_revision": "a82ee83a248784fe6cb8bd1c4b726eae1473d6e9",
                "overlay_source": "device/akita/akita-m1-overlay.dts (GPL-2.0-only)",
                "toolchain_lock": "Omamobile tools/toolchain.lock pins AOSP mkbootimg and libufdt script sources; see boot/README.md"
            }
        }
        (staging / "MANIFEST.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        os.rename(staging, out)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise

    print(f"Packaged akita Android-v4 images at {out}")
    print("No phone commands, AVB footer, vbmeta, or partition writes were used.")
    print("The package is not a demonstrated RAM-only boot image and is not installable as-is.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
