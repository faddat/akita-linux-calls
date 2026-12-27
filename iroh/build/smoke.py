#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Run a local identity smoke test on Linux arm64 without binding sockets."""

import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile


def require(condition, message):
    if not condition:
        raise SystemExit(message)


def smoke(binary):
    metadata = subprocess.check_output(
        ["readelf", "-W", "-h", "-l", "-d", binary],
        text=True,
        env={**os.environ, "LC_ALL": "C"},
    )
    require(re.search(r"Machine:\s+AArch64\b", metadata), "expected AArch64 ELF")
    require(re.search(r"Class:\s+ELF64\b", metadata), "expected ELF64")
    require(
        not re.search(r"^\s*INTERP\b|\(NEEDED\)", metadata, re.MULTILINE),
        "unexpected loader or shared library",
    )

    with tempfile.TemporaryDirectory(prefix="akita-iroh-") as directory:
        key = Path(directory, "identity")
        cmd = [binary, "keygen", "--key", key]
        generated = subprocess.run(cmd, timeout=10, capture_output=True)
        require(generated.returncode == 0, "keygen failed")
        require(
            re.fullmatch(rb"[0-9a-f]{64}\n", generated.stdout), "unexpected endpoint ID"
        )
        info = key.lstat()
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, "invalid key file")
        require(
            stat.S_IMODE(info.st_mode) == 0o600 and info.st_size == 32,
            "invalid key mode or size",
        )
        original = key.read_bytes()
        second = subprocess.run(cmd, timeout=10, capture_output=True)
        require(
            second.returncode > 0 and key.read_bytes() == original,
            "key overwrite check failed",
        )

    print(
        "PASS static AArch64 ELF, identity generation, private mode and overwrite refusal"
    )


if __name__ == "__main__":
    require(len(sys.argv) == 2, f"usage: {sys.argv[0]} /path/to/akita-iroh")
    smoke(Path(sys.argv[1]).resolve(strict=True))
