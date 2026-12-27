#!/usr/bin/env python3
"""Stage Akita Bluetooth patch firmware from an owner-supplied factory image."""

from __future__ import annotations

import argparse
import os
import tempfile
from pathlib import Path

from stage_firmware import extract_member, extract_vendor, sha256


SOURCE_MEMBER = "firmware/brcm/BCM.hcd"
DESTINATION = "brcm/BCM.google,zuma-akita.hcd"


def stage(image: Path, output: Path, seven_zip: str = "7z") -> str:
    image = image.resolve()
    output = output.resolve()
    if not image.is_file():
        raise ValueError(f"image does not exist: {image}")
    if output.exists() and any(output.iterdir()):
        raise ValueError(f"output directory is not empty: {output}")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="akita-bt-") as temporary:
        work = Path(temporary)
        vendor = extract_vendor(image, work)
        stage_dir = work / "root"
        target = stage_dir / DESTINATION
        target.parent.mkdir(parents=True, exist_ok=True)
        extract_member(vendor, SOURCE_MEMBER, target, seven_zip)
        digest = sha256(target)
        (stage_dir / "MANIFEST.sha256").write_text(
            f"{digest}  {DESTINATION}\n", encoding="ascii"
        )
        (stage_dir / "SOURCE").write_text(
            f"device=akita\nboard=google,zuma-akita\nsource={image.name}\n"
            f"source_sha256={sha256(image)}\n",
            encoding="utf-8",
        )
        if output.exists():
            output.rmdir()
        os.replace(stage_dir, output)
    return digest


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path, help="owner's factory ZIP or raw vendor.img")
    parser.add_argument("output", type=Path, help="new, empty private output directory")
    parser.add_argument("--7z", dest="seven_zip", default="7z", help="7-Zip executable")
    args = parser.parse_args()
    stage(args.image, args.output, args.seven_zip)
    print(f"Staged Akita Bluetooth firmware under {args.output}")
    print("Verify with: cd OUTPUT && sha256sum -c MANIFEST.sha256")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
