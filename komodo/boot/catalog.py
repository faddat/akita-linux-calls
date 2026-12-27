#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Compare an entire local Komodo archive with a published Google SHA-256."""

import argparse
import hashlib
import stat
from pathlib import Path
from typing import NamedTuple


class Reference(NamedTuple):
    month: str  # Listed release month. No security patch or rollback assumption.
    factory: str
    ota: str


# Pixel 9 Pro XL only, Android 17 rows reviewed 2026-12-27.
# https://developers.google.cn/android/images?hl=en#komodo
# https://developers.google.cn/android/ota?hl=en#komodo
REFERENCES = {
    "CP2A.260605.012": Reference(
        "2026-06",
        "ac4d256a74021e5a2cf833ba9a383445a2c6c4fc7c6659a6c9eac0419b8be142",
        "f0c96b29f50910696b944d851f6a95836e243946e1aa2a85eab0c5ec3d2a0268",
    ),
    "CP2A.260605.012.C1": Reference(
        "2026-06",  # Rogers
        "7075e1c9c0513a6ce64e649a5893762b0800972b33e12d0680035d95cd942c9e",
        "bbe38be6797f8454f247cdcfc709c048812b5fc60809edeb0da928c7bd443641",
    ),
    "CP2A.260705.006": Reference(
        "2026-07",
        "3f39b4fc76870360cc1bb75315bcb5ee531a141368b962899b9d89f1149675b9",
        "ca571367699356f773a986113103a773b9d182cf51a6532451b3cd9998b0cb45",
    ),
    "CP2A.260705.006.A1": Reference(
        "2026-07",  # Rogers
        "8b3396acd8069b4744e2229b2d7828cfe82f4636375b0a6dcf0ecbd364b9891f",
        "2fed83042db64370913769a78389c9d4330ed4e461769318bd8bb4551c264dd3",
    ),
    "CP2A.260805.005": Reference(
        "2026-08",
        "59fd830dfbcf82baa0fa6e901bad6948bcb14f56c6d0326d7c5d44002ece905c",
        "ef2621329d03e4cf547d672c45bed73c5781656269732693d625010e2771d4cc",
    ),
    "CP2A.260805.005.A1": Reference(
        "2026-08",  # Rogers
        "40742477715f15f4c10aae42022b4fbff877c9b5dc85902b1c9217576bad41d4",
        "bc36a54453533529db76db224c900e40b7bf8cc82788c7143c3228c1c322e638",
    ),
    "CP3A.260905.009": Reference(
        "2026-09",
        "99eb621a9cf1974548a356018a6556df8f2fc31fb5260d586469997857f5e1ba",
        "01c697937709f2a292483e8fc7382e4c78ddec664c57d4501f47cd74a2751897",
    ),
    "CP3A.261005.005": Reference(
        "2026-10",
        "e20ec02c42c653654713bf767e979255e0d59759d70c71aeab53d46a0dd62adc",
        "c6145c2141eb6a07e0197a1298f1d6e2822d91b867093e58734a7f35742b9163",
    ),
    "CP4A.261105.040.A1": Reference(
        "2026-11",
        "ef15b7ca51ba393a836cbb07727d9b24aeecec80a9a40b11d5fe0dcef63a3aa5",
        "e174085532dbb9e588c67d489b5f4d0165a2d7dfaa6051984e5b38422fb24266",
    ),
    "CP4A.261205.008.B2": Reference(
        "2026-12",
        "323a32e68014b47d6b88d0f4041f00822a14f7677eeaf9c652202ae67bd44053",
        "507eb8b8c66ff5a11840c0386d7a8678d2feaabaf531e1537936db1aedf2633e",
    ),
}


def verify(path: Path, build: str, kind: str) -> str:
    if build not in REFERENCES or kind not in {"factory", "ota"}:
        raise ValueError("unsupported Komodo build or package kind")
    if not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError("expected a regular archive file")
    digest = hashlib.sha256()
    with path.open("rb") as archive:
        for block in iter(lambda: archive.read(1024 * 1024), b""):
            digest.update(block)
    result = digest.hexdigest()
    if result != getattr(REFERENCES[build], kind):
        raise ValueError("SHA-256 differs from the published Komodo archive")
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
    print(f"Matched Google Komodo {args.build} {args.kind} SHA-256 {digest}")
    print("Device identity, rollback state and recovery remain unverified.")


if __name__ == "__main__":
    main()
