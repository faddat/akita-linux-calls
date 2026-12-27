#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Compare an entire local Husky archive with a published Google SHA-256."""

import argparse
import hashlib
import stat
from pathlib import Path
from typing import NamedTuple


class Reference(NamedTuple):
    month: str  # Listed release month. No security patch or rollback assumption.
    factory: str
    ota: str


# Pixel 8 Pro only, Android 17 rows reviewed 2026-12-27.
# https://developers.google.cn/android/images?hl=en#husky
# https://developers.google.cn/android/ota?hl=en#husky
REFERENCES = {
    "CP2A.260605.012": Reference(
        "2026-06",
        "d50f8062e1d4f63c2622ab7509458aac5f34a43de28eaf6e386ceadcc61d8bb8",
        "925c3118a4475703c9fe0e9f4ab0fbbbf5b594c5a20fa7df6a27c1c6e29084f3",
    ),
    "CP2A.260705.006": Reference(
        "2026-07",
        "999ddd898485bb8ce519ff2e081bb63734f1d08e6ad9f10e47a51894d9a600d0",
        "adca0996a7c3e15306b280916b0bd0a05df65ecdafd529c9fec6f44f4b6437e6",
    ),
    "CP2A.260805.005": Reference(
        "2026-08",
        "5ca61b46ecc1b72a1d38d96bb2fc8d228535417cfa652c631cdbc996f97e2aa3",
        "c88a25d5ce37c4506528226e20cecc349f16051c3cc76e41c8dd7b532b934c26",
    ),
    "CP3A.260905.009": Reference(
        "2026-09",
        "11774de05e7a7ec10faebd24e7c5c42b83630f634a59928e3390fe88f4acaa44",
        "d674a13621d1ab43eed6cbd69f2c3fe889a07bb504faef1c2ff4786a4f4ecb73",
    ),
    "CP3A.261005.005": Reference(
        "2026-10",
        "4b94ad0e6fb16300be9067e1c5e5cec123a56edefe330832b4bf05192e6ec7d8",
        "56f1a58664d5ef6d383fb4fb777ddcc7a415d7e4346909e2c4b234fe652009b0",
    ),
    "CP4A.261105.040.A1": Reference(
        "2026-11",
        "03e02c8b011c39546f058af2f9195a7ed0494b74e9dd253c37c576adc8b1a277",
        "19889631becd031583dec70f5cfc5370bc07fad85b3a681c33c2d31effdf10a6",
    ),
    "CP4A.261205.008.B2": Reference(
        "2026-12",
        "b9c1c892c6b8e2f49ac12c39ef36d6c7eeae759d20eb069ead1e99e87871164f",
        "2ca9e1eb2171e8dc73a9d6b0940d4e74fa1685004c7220e4436685fb87426f4f",
    ),
}


def verify(path: Path, build: str, kind: str) -> str:
    if build not in REFERENCES or kind not in {"factory", "ota"}:
        raise ValueError("unsupported Husky build or package kind")
    if not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError("expected a regular archive file")
    digest = hashlib.sha256()
    with path.open("rb") as archive:
        for block in iter(lambda: archive.read(1024 * 1024), b""):
            digest.update(block)
    result = digest.hexdigest()
    if result != getattr(REFERENCES[build], kind):
        raise ValueError("SHA-256 differs from the published Husky archive")
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", required=True, choices=REFERENCES)
    parser.add_argument("--kind", required=True, choices=["factory", "ota"])
    parser.add_argument("archive", type=Path)
    args = parser.parse_args()
    try:
        digest = verify(args.archive, args.build, args.kind)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(f"Matched Google Husky {args.build} {args.kind} SHA-256 {digest}")
    print("Device identity, rollback state and recovery remain unverified.")


if __name__ == "__main__":
    main()
