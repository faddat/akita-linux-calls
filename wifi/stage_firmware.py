#!/usr/bin/env python3
"""Stage Pixel 8a BCM4383 Wi-Fi firmware from an owner-supplied factory image.

The factory image is read only. Proprietary firmware is written only to the
explicit output directory and is not part of this source tree.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from zipfile import BadZipFile, ZipFile


BOARD = "google,zuma-akita"
FILES = {
    "firmware/fw_bcmdhd.bin_4383_a3": f"brcm/brcmfmac4383-pcie.{BOARD}.bin",
    "firmware/bcmdhd.cal_4383_a3": f"brcm/brcmfmac4383-pcie.{BOARD}.txt",
    "firmware/bcmdhd_clm.blob_4383_a3": f"brcm/brcmfmac4383-pcie.{BOARD}.clm_blob",
    "firmware/bcmdhd_txcap.blob_4383_a3": f"brcm/brcmfmac4383-pcie.{BOARD}.txcap_blob",
}
MAX_VENDOR_BYTES = 2 * 1024**3


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def extract_vendor(image: Path, work: Path) -> Path:
    """Return the raw vendor image, extracting only that entry from a ZIP."""
    if image.suffix.lower() != ".zip":
        if not image.is_file():
            raise ValueError(f"vendor image does not exist: {image}")
        return image
    vendor = work / "vendor.img"
    try:
        with ZipFile(image) as archive:
            try:
                metadata = archive.read("android-info.txt").decode("ascii")
            except (KeyError, UnicodeDecodeError) as exc:
                raise ValueError("factory ZIP must contain readable android-info.txt") from exc
            if "require board=akita" not in metadata.splitlines():
                raise ValueError("factory ZIP is not identified for board=akita")
            info = archive.getinfo("vendor.img")
            if info.file_size > MAX_VENDOR_BYTES:
                raise ValueError("vendor.img is unexpectedly large")
            with archive.open(info) as source, vendor.open("xb") as target:
                shutil.copyfileobj(source, target, 1024 * 1024)
    except (BadZipFile, KeyError) as exc:
        raise ValueError("input ZIP must contain vendor.img") from exc
    return vendor


def extract_member(archive: Path, member: str, output: Path, seven_zip: str) -> None:
    """Extract one exact file from ext4 without mounting or changing the image."""
    with output.open("xb") as target:
        proc = subprocess.run(
            [seven_zip, "e", "-so", str(archive), member],
            stdout=target,
            stderr=subprocess.PIPE,
            check=False,
        )
    if proc.returncode or output.stat().st_size == 0:
        output.unlink(missing_ok=True)
        detail = proc.stderr.decode(errors="replace").strip()
        raise RuntimeError(f"cannot extract {member} from vendor image: {detail}")


def stage(image: Path, output: Path, seven_zip: str = "7z") -> dict[str, str]:
    image = image.resolve()
    output = output.resolve()
    if not image.is_file():
        raise ValueError(f"image does not exist: {image}")
    if output.exists() and any(output.iterdir()):
        raise ValueError(f"output directory is not empty: {output}")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="akita-wifi-") as temporary:
        work = Path(temporary)
        vendor = extract_vendor(image, work)
        stage_dir = work / "root"
        records: dict[str, str] = {}
        for source, destination in FILES.items():
            target = stage_dir / destination
            target.parent.mkdir(parents=True, exist_ok=True)
            extract_member(vendor, source, target, seven_zip)
            records[destination] = sha256(target)
        (stage_dir / "MANIFEST.sha256").write_text(
            "".join(f"{digest}  {name}\n" for name, digest in sorted(records.items())),
            encoding="ascii",
        )
        (stage_dir / "SOURCE").write_text(
            f"device=akita\nboard={BOARD}\nsource={image.name}\n"
            f"source_sha256={sha256(image)}\n",
            encoding="utf-8",
        )
        if output.exists():
            output.rmdir()
        os.replace(stage_dir, output)
    return records


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path, help="owner's factory ZIP or raw vendor.img")
    parser.add_argument("output", type=Path, help="new, empty private output directory")
    parser.add_argument("--7z", dest="seven_zip", default="7z", help="7-Zip executable")
    args = parser.parse_args()
    records = stage(args.image, args.output, args.seven_zip)
    print(f"Staged {len(records)} akita BCM4383 files in {args.output}")
    print("Verify with: cd OUTPUT && sha256sum -c MANIFEST.sha256")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
