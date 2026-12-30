# SPDX-License-Identifier: GPL-2.0-only
"""Paired USB-only arguments and a new local key for one test session."""

from ipaddress import IPv4Address
import os
import re
import stat
import subprocess


PHONE = "169.254.42.1"
PORT = 7791
BINARY = "/usr/local/bin/akita-iroh"
APP = "org.akita.IrohCheck.desktop"


def require(ok):
    if not ok:
        raise ValueError("Expected a private, paired USB lab")


def parse_pairs(pairs):
    require(len(dict(pairs)) == len(pairs))
    return dict(pairs)


def identity(value):
    require(isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value))
    return value


def address(source):
    require(isinstance(source, str))
    ip = IPv4Address(source)
    require(ip.is_link_local and 1 <= ip.packed[2] <= 254
            and source not in {PHONE, "169.254.43.1", "169.254.44.1"})
    return source


def command(binary, key, peer, source, *, phone):
    host = address(source)
    local, remote = (PHONE, host) if phone else (host, PHONE)
    return [str(binary), "run", "--key", str(key), "--peer-id", identity(peer),
            "--bind", f"{local}:{PORT}", "--peer-addr", f"{remote}:{PORT}"]


def private(path, mode, size=None):
    st = path.lstat()
    require(st.st_uid == os.geteuid() and stat.S_IMODE(st.st_mode) == mode)
    if size is None:
        require(stat.S_ISDIR(st.st_mode))
    else:
        require(stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and st.st_size == size)


def keygen(binary, path):
    private(path.parent, 0o700)
    public = subprocess.check_output([str(binary), "keygen", "--key", str(path)],
                                     stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                     timeout=8, text=True)
    private(path, 0o600, 32)
    return identity(public.removesuffix("\n"))
