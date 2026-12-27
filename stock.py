"""Prepare local comparison fixtures from the matching inner Google image ZIP."""

from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path
from struct import unpack_from
from subprocess import run
from tempfile import TemporaryDirectory
from zipfile import ZipFile

STOCK = Path(__file__).resolve().parent / "stock"
# These hashes pin the hardware layout and offsets of CP4A.261205.008.B2.
DTBO = "ea7651871f992a60bacc80667cfc9e35398d983aa01f9b2d7cb5cad3a614d8b6"
VENDOR = "50ee08f1386ce072ff163b9f5e7d19c98fbd974d56de6ec24b0ed73c1b51fb54"


def read_image(archive, name, expected):
    if archive.getinfo(name).file_size > 64 * 1024**2:
        raise ValueError(f"Unexpected size for {name}")
    data = archive.read(name)
    if sha256(data).hexdigest() != expected:
        raise ValueError(f"Expected akita CP4A.261205.008.B2 for {name}")
    return data


def prepare(image):
    with ZipFile(image) as archive:
        overlays = read_image(archive, "dtbo.img", DTBO)
        vendor = read_image(archive, "vendor_kernel_boot.img", VENDOR)
    magic, _, _, stride, count, table = unpack_from(">6I", overlays)
    if magic != 0xD7B7AB1E or count <= 18:
        raise ValueError("Missing overlay 18")
    size, pos, board, rev = unpack_from(">4I", overlays, table + 18 * stride)
    if (board, rev) != (0x40406, 0x10000):
        raise ValueError("Unexpected board ID or revision")
    STOCK.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=STOCK) as tmp:
        work = Path(tmp)
        overlay = work / "akita.dtbo"
        overlay.write_bytes(overlays[pos : pos + size])
        base = work / "base.dtb"
        for offset in (6436864, 6822358, 7207844, 7594198):
            magic, length = unpack_from(">II", vendor, offset)
            if magic != 0xD00DFEED or offset + length > len(vendor):
                raise ValueError(f"Invalid DTB at {offset}")
            base.write_bytes(vendor[offset : offset + length])
            target = work / f"full-base-{offset}.dtb"
            run(["fdtoverlay", "-i", base, "-o", target, overlay], check=True)
        for target in work.glob("full-base-*.dtb"):
            target.replace(STOCK / target.name)
    print("Prepared four local stock trees under stock/.")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path, help="image-akita-cp4a.261205.008.b2.zip")
    prepare(parser.parse_args().image)
