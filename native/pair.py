#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Create a private mixed QEMU pair from two complete, trusted Manjaro lab builds."""
import argparse
import hashlib
import os
from pathlib import Path
import re
import shutil

from lab import NAMES, require_private, ssh_config

COMMON = ("Image", "root.sqfs", "client", "client.pub")
GUEST = ("host.pub", "initramfs.cpio.lz4")
ALL = {*COMMON, *(f"{name}/{item}" for name in NAMES for item in GUEST)}


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def manifest(directory):
    require_private(directory)
    check = directory / "SHA256SUMS"
    if check.is_symlink() or not check.is_file() or check.stat().st_size > 4096:
        raise ValueError("Missing or invalid source manifest")
    rows = check.read_text(encoding="ascii").splitlines()
    values = {}
    for row in rows:
        checksum, sep, filename = row.partition("  ")
        if (not sep or filename not in ALL or filename in values
                or not re.fullmatch("[0-9a-f]{64}", checksum)):
            raise ValueError("Unexpected lab manifest entry")
        values[filename] = checksum
    if set(values) != ALL:
        raise ValueError("Incomplete source lab")
    return values


def pair(first, second, output):
    if first.samefile(second) or any(x.is_symlink() for x in (first, second)):
        raise ValueError("Choose two different private lab directories")
    checks = [manifest(src) for src in (first, second)]
    if checks[0]["client"] == checks[1]["client"]:
        raise ValueError("Build independent lab SSH credentials")
    output.mkdir(mode=0o700)
    try:
        hashes = []
        for name, source, expected in zip(NAMES, (first, second), checks):
            (output / name).mkdir(mode=0o700)
            for item in (*COMMON, *(f"{name}/{filename}" for filename in GUEST)):
                src = source / item
                if src.is_symlink() or not src.is_file():
                    raise ValueError(f"Invalid input {item}")
                target = item if name == "one" or item not in COMMON else f"{name}/{item}"
                dest = output / target
                shutil.copyfile(src, dest)
                dest.chmod(0o600)
                if digest(dest) != expected[item]:
                    raise ValueError(f"Checksum mismatch for {name} {item}")
                hashes.append(f"{expected[item]}  {target}\n")
        (output / "SHA256SUMS").write_text("".join(hashes), encoding="ascii")
        require_private(output)
        ssh_config(output)
    except BaseException:
        shutil.rmtree(output)
        raise
    print("Private QEMU pair created. Keep images and SSH identities local.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("first", type=Path)
    parser.add_argument("second", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    pair(args.first.absolute(), args.second.absolute(), args.output.absolute())


if __name__ == "__main__":
    main()
