#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Fetch a pinned, optional desktop test classpath into a new private directory."""

import argparse
import hashlib
import os
from pathlib import Path
import re
import subprocess
import tempfile

LOCK = Path(__file__).with_name("dependencies.txt")
CENTRAL = "https://repo.maven.apache.org/maven2"
GOOGLE = "https://dl.google.com/dl/android/maven2"


def artifacts():
    seen = set()
    for line in LOCK.read_text(encoding="ascii").splitlines():
        digest, size, group, name, version, ext = line.split()
        if (
            not re.fullmatch("[0-9a-f]{64}", digest)
            or not 1 <= int(size) < 256 * 1024**2
            or ext not in ("jar", "aar")
            or not all(
                re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", field)
                and ".." not in field
                for field in (name, version, group)
            )
        ):
            raise ValueError("Invalid fixture lock")
        filename = f"{name}-{version}.{ext}"
        if filename in seen:
            raise ValueError("Duplicate test artifact")
        seen.add(filename)
        site = GOOGLE if group.startswith("androidx.") else CENTRAL
        url = f"{site}/{group.replace('.', '/')}/{name}/{version}/{filename}"
        yield filename, int(size), digest, url


def verified(path, size, digest):
    if path.is_symlink() or not path.is_file() or path.stat().st_size != size:
        raise ValueError("Missing or invalid test dependency: " + path.name)
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
            raise ValueError("Wrong test dependency digest: " + path.name)


def fetch(destination):
    os.umask(0o077)
    destination.mkdir(mode=0o700)
    for filename, size, digest, url in artifacts():
        with tempfile.TemporaryDirectory(dir=destination) as folder:
            temp = Path(folder) / filename
            subprocess.run(
                [
                    "curl",
                    "-q",
                    "--fail",
                    "--silent",
                    "--show-error",
                    "--proto",
                    "=https",
                    "--retry",
                    "2",
                    "--max-time",
                    "240",
                    "--max-filesize",
                    str(size),
                    "--output",
                    temp,
                    url,
                ],
                check=True,
            )
            verified(temp, size, digest)
            temp.rename(destination / filename)
        print("Verified", filename, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    fetch(parser.parse_args().destination)
