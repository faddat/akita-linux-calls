# SPDX-License-Identifier: GPL-2.0-only
"""Consume one synthetic account on an isolated QEMU lab guest only."""
import os
from pathlib import Path
import re
import stat


def read_password(peer, root=Path("/")):
    if type(peer) is not int or peer not in (1, 2):
        raise ValueError("Unknown virtual handset")
    flags = (root / "proc/cmdline").read_text().split()
    if not ({"akita.lab=virt", f"akita.peer={peer}"} <= set(flags)
            and (root / "proc/device-tree/compatible").read_bytes() == b"linux,dummy-virt\0"
            and (root / "sys/class/net/eth1/address").read_text().strip() == f"52:54:00:aa:77:0{peer}"):
        raise ValueError("Expected the matching virtual lab guest")
    path = root / "run/akita-pbx-account" / f"100{peer}"
    for file, mode in [(path.parent, stat.S_IFDIR | 0o700), (path, stat.S_IFREG | 0o400)]:
        info = file.lstat()
        if info.st_uid != os.getuid() or info.st_mode != mode:
            raise ValueError("Unexpected virtual credential owner or permissions")
    if info.st_size != 32 or info.st_nlink != 1:
        raise ValueError("Invalid virtual credential")
    data = path.read_bytes()
    path.unlink()
    if not re.fullmatch(rb"[0-9a-f]{32}", data):
        raise ValueError("Invalid virtual credential")
    return data.decode("ascii")
