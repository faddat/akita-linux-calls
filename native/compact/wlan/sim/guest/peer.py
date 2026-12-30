# SPDX-License-Identifier: GPL-2.0-only
"""Expose one unprivileged test process in the isolated AP namespace."""
import os
from pathlib import Path
import socket
import struct
import sys


SOCKET_PATH = Path("/run/wlab-peer/fixture.sock")


def require(ok):
    if not ok:
        raise ValueError("peer check")


def enter_runtime():
    # Use the same interpreter, class path and environment as the loopback
    # ART test. Import only the test recipe, before changing the root.
    root = Path("/opt/wlab/android")
    require(root.is_mount() and (root / "run/wlab-peer").samefile(SOCKET_PATH.parent))
    sys.path.insert(0, "/opt/wlab")
    from art_test import DEX, ENV
    os.chroot(root)
    os.chdir("/")
    return DEX, ENV


def main():
    require(sys.platform == "linux" and os.getuid() == os.geteuid() == 0)
    require(Path("/proc/device-tree/compatible").read_bytes() == b"linux,dummy-virt\0")
    flags = Path("/proc/cmdline").read_text().split()
    require([f for f in flags if f.startswith("wlab.virtual=")] == ["wlab.virtual=1"])
    require(Path("/sys/module/mac80211_hwsim").is_dir())
    # nsenter changes only the network namespace. Sysfs still shows the station.
    require(sorted(name for _, name in socket.if_nameindex()) == ["ap0", "lo"])
    os.umask(0o077)
    flags = [f for f in flags if f.startswith("wlab.art=")]
    require(flags in ([], ["wlab.art=1"]))
    if flags:
        command, env = enter_runtime()
    os.setgroups([])
    os.setgid(1000)
    os.setuid(1000)
    require(os.getuid() == os.geteuid() == os.getgid() == os.getegid() == 1000)

    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
        listener.bind(str(SOCKET_PATH))
        try:
            listener.listen(1)
            listener.settimeout(120)
            conn, _ = listener.accept()
            with conn:
                creds = conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
                require(struct.unpack("3i", creds)[1] == 1000)
                conn.setblocking(True)
                os.dup2(conn.fileno(), 0)
                os.dup2(conn.fileno(), 1)
        finally:
            SOCKET_PATH.unlink()
    # lab.py supplies /dev/null for stderr and supervises the child through exec.
    if flags:
        os.execve(command[0], command, env)
    else:
        os.execve("/usr/local/bin/mm-chat", ["mm-chat", "--stdio"],
                  {"HOME": "/run/wlab-peer", "PATH": os.defpath})


if __name__ == "__main__":
    try:
        main()
    except Exception:
        raise SystemExit(1) from None
