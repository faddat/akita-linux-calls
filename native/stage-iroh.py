#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Temporarily add the opt-in LAN client while packing a private RAM root."""

from contextlib import ExitStack, contextmanager
from hashlib import sha256
import os
from pathlib import Path
import re
import stat
import struct
import subprocess
import sys

CLIENT = Path(__file__).resolve().parents[1] / "iroh/client"
FILES = ("lan.py", "headset.py", "app.py", "session.py", "voice.py", "style.css")
BIN = Path("usr/local/bin")
LIB = Path("usr/local/lib/akita/iroh")
BINARY = "AKITA_IROH_BINARY"
DIGEST = "AKITA_IROH_SHA256"
# lan.py asks for interactive START approval. The helper path is fixed last.
LAUNCH = b"""#!/bin/sh
exec /usr/bin/python3 -EsB /usr/local/lib/akita/iroh/lan.py "$@" --binary /usr/local/bin/akita-iroh
"""


def read_file(path, limit, executable=False):
    if not path.is_absolute() or path.resolve(strict=True) != path or not path.is_file():
        raise ValueError(f"Expected an absolute, unlinked regular file for {path.name}")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        meta = os.fstat(fd)
        if (not stat.S_ISREG(meta.st_mode) or meta.st_nlink != 1 or meta.st_mode & 0o6022
                or not 0 < meta.st_size <= limit or (executable and not meta.st_mode & 0o100)):
            raise ValueError(f"Unsafe input file for {path.name}")
        data = stream.read(limit + 1)
        if len(data) != meta.st_size:
            raise ValueError(f"Input changed while reading {path.name}")
        return data


def check_elf(data):
    # The pinned musl build emits little-endian ET_EXEC, System V or Linux ABI.
    if len(data) < 4096 or data[:7] != b"\x7fELF\x02\x01\x01" or data[7] not in (0, 3):
        raise ValueError("Expected a Linux ELF64 executable")
    kind, arch, version, entry, offset = struct.unpack_from("<HHIQQ", data, 16)
    header, stride, count = struct.unpack_from("<HHH", data, 52)
    if ((kind, arch, version) != (2, 183, 1) or (header, stride) != (64, 56)
            or offset < header or not 1 <= count <= 256 or offset + count * stride > len(data)):
        raise ValueError("Expected a static AArch64 executable")
    executable = False
    for index in range(count):
        tag, flags, start, address, _, size, memory, _ = struct.unpack_from(
            "<IIQQQQQQ", data, offset + index * stride)
        if tag in (2, 3):  # PT_DYNAMIC, PT_INTERP
            raise ValueError("Dynamic executables are unsupported")
        if start + size > len(data) or (tag == 1 and size > memory):
            raise ValueError("Invalid ELF segment")
        if tag == 1 and flags & 1 and address <= entry < address + size:
            executable = True
    if not executable:
        raise ValueError("No executable load segment for the entry point")


def inputs(env):
    if BINARY not in env and DIGEST not in env:
        return {}
    if not env.get(BINARY) or not re.fullmatch("[0-9a-fA-F]{64}", env.get(DIGEST, "")):
        raise ValueError(f"Set {BINARY} and {DIGEST} together, or unset both")
    data = read_file(Path(env[BINARY]), 64 << 20, executable=True)
    if sha256(data).hexdigest() != env[DIGEST].lower():
        raise ValueError("Iroh binary digest mismatch")
    check_elf(data)
    return {
        BIN / "akita-iroh": data,
        BIN / "akita-iroh-lan": LAUNCH,
        **{LIB / name: read_file(CLIENT / name, 1 << 20) for name in FILES},
    }


@contextmanager
def staged(root, files):
    # stage-root.sh and pack-root.sh already created both parent directories.
    marker = root / "etc/systemd/system/akita-access.service"
    if (root.name != "root" or root == Path("/root") or root.resolve(strict=True) != root
            or not marker.is_file() or marker.resolve() != marker):
        raise ValueError("Expected an offline Akita staging root")
    for parent in (root / BIN, root / LIB.parent):
        if not parent.is_dir() or parent.resolve() != parent:
            raise ValueError("Unsafe staging destination")
    # Fail closed even during a default build following an interrupted pack.
    for name in (LIB, BIN / "akita-iroh", BIN / "akita-iroh-lan", "opt/akita-iroh", "run/akita-iroh"):
        if os.path.lexists(root / name):
            raise ValueError(f"Stale Iroh files at {name}. Use a fresh staging tree.")
    expected = {BIN / "akita-iroh", BIN / "akita-iroh-lan", *(LIB / n for n in FILES)}
    if files and set(files) != expected:
        raise ValueError("Unexpected Iroh staging payload")
    with ExitStack() as cleanup:
        if files:
            (root / LIB).mkdir()
            cleanup.callback((root / LIB).rmdir)
            (root / LIB).chmod(0o755)
            for name, data in files.items():
                path = root / name
                with path.open("xb") as stream:
                    cleanup.callback(path.unlink)
                    stream.write(data)
                    os.fchmod(stream.fileno(), 0o755 if name.parent == BIN else 0o644)
            print("Including Iroh LAN tools. No identity, pairing or autostart.", flush=True)
        yield


def main(args):
    files = inputs(os.environ)
    if args == ["--check"]:
        if not files:
            raise ValueError(f"Set {BINARY} and {DIGEST} for an opt-in build")
        return 0
    if len(args) < 3 or args[0] != "mksquashfs":
        raise ValueError("Expected --check or mksquashfs STAGED_ROOT OUTPUT [options]")
    with staged(Path(args[1]), files):
        return subprocess.call(args)


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except (OSError, ValueError) as exc:
        sys.exit(f"Iroh staging failed. {exc}")
