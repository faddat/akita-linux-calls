#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Build or audit private, unsigned Pixel 9 Pro XL lab images. Host only."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile

from catalog import REFERENCES
from layout import BOARD_ID, BOARD_REV, LIMITS, ORIGINAL, STAGE1, Payload, regular, require


ROOT = Path(__file__).resolve().parents[2]
LOCK = ROOT / "boot/toolchain.lock.json"
# Reuse only the device-neutral newc and hash helpers. No Akita build entry point.
COMMON = runpy.run_path(str(ROOT / "boot/build.py"))
SHA256 = COMMON["sha256"]
TOOLS = (
    "system/tools/mkbootimg/mkbootimg.py",
    "system/tools/mkbootimg/gki/generate_gki_certificate.py",
    "system/libufdt/utils/src/mkdtboimg.py",
)
MANIFEST = "MANIFEST.json"


def compress(data: bytes) -> bytes:
    return subprocess.run(["lz4", "-l", "-9", "-q", "-c"], input=data,
                          stdout=subprocess.PIPE, check=True).stdout


def checked_release(board: Path, dtb: Path, selector: Path, kernel: Path) -> str:
    """Bind the checker and vendor header to the verified initramfs and Image."""
    result = subprocess.run([sys.executable, "-B", str(ROOT / "native/board_check.py"),
                             "--device", "komodo", str(board)], check=True, stdout=subprocess.PIPE)
    metadata = json.loads(result.stdout)
    require(isinstance(metadata, dict) and metadata.get("status") == "verified",
            "expected a verified Komodo board")
    release = metadata.get("release")
    require(release in (ORIGINAL, STAGE1), "unrecognized Komodo kernel release")
    profile = "peripherals" if release == STAGE1 else "kernel"
    checked = subprocess.run([sys.executable, "-B", str(ROOT / "komodo" / profile / "check.py"),
                              "--dtb", str(dtb), "--selector", str(selector), "--image", str(kernel)],
                             check=True, stdout=subprocess.PIPE)
    report = json.loads(checked.stdout)
    require(isinstance(report, dict) and report.get("release") == release, "checker release mismatch")
    print(result.stdout.decode().strip())
    print(checked.stdout.decode().strip())
    return release


def inputs(board: Path, selector: Path) -> tuple[Payload, dict[str, str]]:
    kernel = board / "Image"
    ramdisk = board / "initramfs.cpio.lz4"
    dtb = board / "zumapro-komodo.dtb"
    paths = {"Image": kernel, "initramfs.cpio.lz4": ramdisk,
             "zumapro-komodo.dtb": dtb, "selector.dtbo": selector}
    for path, limit in zip(paths.values(), (256 << 20, 64 << 20, 2 << 20, 4096), strict=True):
        regular(path, limit)
    before = {name: SHA256(path) for name, path in paths.items()}
    release = checked_release(board, dtb, selector, kernel)
    payload = Payload(compress(kernel.read_bytes()), compress(COMMON["newc_empty"]()),
                      ramdisk.read_bytes(), dtb.read_bytes(), selector.read_bytes(), release)
    require(before == {name: SHA256(path) for name, path in paths.items()}, "inputs changed during check")
    return payload, before


def tools_in(source: Path, scratch: Path) -> tuple[Path, Path]:
    """Copy only verified tool bytes, excluding any unreviewed import siblings."""
    pins = {item["path"]: item["sha256"] for item in json.loads(LOCK.read_bytes())["files"]}
    for relative in TOOLS:
        regular(source / relative, 1 << 20)
        data = (source / relative).read_bytes()
        require(hashlib.sha256(data).hexdigest() == pins[relative], f"unverified AOSP tool {relative}")
        target = scratch / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    return scratch / TOOLS[0], scratch / TOOLS[2]


def write_images(payload: Payload, month: str, source: Path, scratch: Path, out: Path) -> None:
    mkboot, mkdtbo = tools_in(source, scratch)
    kernel, empty, ramdisk, dtb, selector = (
        scratch / name for name in ("Image.lz4", "empty.lz4", "initrd.lz4", "komodo.dtb", "mp.dtbo")
    )
    kernel.write_bytes(payload.kernel_lz4)
    empty.write_bytes(payload.empty_lz4)
    ramdisk.write_bytes(payload.ramdisk_lz4)
    dtb.write_bytes(payload.dtb)
    selector.write_bytes(payload.selector)
    python = [sys.executable, "-E", "-s", "-B", "-S"]
    boot = python + [str(mkboot), "--header_version", "4"]
    subprocess.run([*boot, "--kernel", kernel, "--output", out / "boot.img"], check=True)
    subprocess.run([*boot, "--ramdisk", empty, "--os_version", "17.0.0",
                    "--os_patch_level", month, "--output", out / "init_boot.img"], check=True)
    for name, line, fragment, extra in (
        ("vendor_boot.img", payload.vendor_cmdline, empty, []),
        ("vendor_kernel_boot.img", "", ramdisk, ["--dtb", dtb]),
    ):
        subprocess.run([*boot, "--pagesize", "2048", "--vendor_cmdline", line, *extra,
                        "--ramdisk_type", "1", "--ramdisk_name", "",
                        "--vendor_ramdisk_fragment", fragment, "--vendor_boot", out / name], check=True)
    subprocess.run([*python, mkdtbo, "create", out / "dtbo.img", "--page_size=4096",
                    f"--id={BOARD_ID:#x}", f"--rev={BOARD_REV:#x}", selector], check=True)


def private_directory(path: Path) -> bool:
    return (not path.is_symlink() and path.is_dir() and path.stat().st_uid == os.getuid()
            and not path.stat().st_mode & 0o077)


def audit(out: Path, build: str, payload: Payload, digests: dict[str, str], *, creating=False) -> None:
    require(private_directory(out),
            "expected a private lab output directory")
    expected = set(LIMITS) if creating else {*LIMITS, MANIFEST}
    require({item.name for item in out.iterdir()} == expected, "unexpected lab package contents")
    for name in expected:
        path = out / name
        regular(path, LIMITS.get(name, 16384))
        info = path.lstat()
        require(info.st_uid == os.getuid() and info.st_nlink == 1 and not info.st_mode & 0o077,
                "lab files must be owner-private without extra hard links")
    month = REFERENCES[build].month
    payload.check(out, month)
    manifest = {
        "format": "komodo-unsigned-lab-v1",
        "device": "komodo",
        "installable": False,
        "avb": "absent",
        "hardware_tested": False,
        "temporary_boot_verified": False,
        "reference_only": build,
        "lab_header": {"os": "17.0.0", "month": month},
        "dtbo": {"board_id": hex(BOARD_ID), "board_rev": hex(BOARD_REV)},
        "toolchain_lock_sha256": SHA256(LOCK),
        "input_sha256": digests,
        "images": {name: {"size": (out / name).stat().st_size, "sha256": SHA256(out / name)}
                   for name in LIMITS},
    }
    if payload.release == STAGE1:
        manifest["kernel_release"] = payload.release
        manifest["vendor_cmdline"] = payload.vendor_cmdline
    canonical = (json.dumps(manifest, sort_keys=True, indent=2) + "\n").encode()
    if creating:
        (out / MANIFEST).write_bytes(canonical)
    else:
        require((out / MANIFEST).read_bytes() == canonical, "lab manifest mismatch")


def execute(args: argparse.Namespace) -> None:
    out = args.out.absolute()
    parent = out.parent.resolve(strict=True)
    require(ROOT != parent and ROOT not in parent.parents, "keep lab output outside the repository")
    require(private_directory(parent), "lab parent must be private")
    if args.mode == "build":
        require(not os.path.lexists(out), "refusing existing output")
    payload, digests = inputs(args.board.absolute(), args.selector.absolute())
    if args.mode == "check":
        audit(out, args.reference, payload, digests)
        return
    with tempfile.TemporaryDirectory(prefix=".komodo-", dir=parent) as temp:
        scratch = Path(temp)
        images = scratch / "images"
        images.mkdir(mode=0o700)
        write_images(payload, REFERENCES[args.reference].month, args.tools, scratch, images)
        for name in LIMITS:
            (images / name).chmod(0o600)
        audit(images, args.reference, payload, digests, creating=True)
        (images / MANIFEST).chmod(0o600)
        require(not os.path.lexists(out), "refusing existing output")
        images.rename(out)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    for mode in ("build", "check"):
        command = modes.add_parser(mode)
        command.add_argument("--board", type=Path, required=True)
        command.add_argument("--selector", type=Path, required=True)
        command.add_argument("--reference", choices=REFERENCES, required=True,
                             help="lab header month from a public listing, no phone identity inferred")
        command.add_argument("--out", type=Path, required=True)
        if mode == "build":
            command.add_argument("--tools", type=Path, required=True)
    try:
        execute(parser.parse_args())
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        parser.error(str(exc))
    print("Validated five unsigned Komodo lab images. No AVB or hardware qualification. Do not install.")


if __name__ == "__main__":
    main()
