# SPDX-License-Identifier: GPL-2.0-only
"""Install a Call Preview in a newly booted, disposable full Manjaro guest."""
import hashlib
import json
import os
from pathlib import Path
import platform
import stat
import subprocess
import sys
import time

LIB = Path("/usr/local/lib/akita/call-preview")
APP = Path("/usr/share/applications/org.manjaro.MobileChat.VoiceLab.desktop")
MARKER = Path("/run/akita-full-pair")
TRANSPORT = b"virt eth0 10.0.2.15\n"
# This is also the wire order. No path or mode comes from the sender.
FILES = ("mm-chat", "app.py", "chat.py", "style.css", "org.manjaro.MobileChat.svg", "FullCalls.svg",
         "voice_lab.py", "preview_pair.py", "voice_fixture.py", "voice_demo.py", "full_pair.py", APP.name)
OK = b"AKITA_SILENT_PAIR_READY\n"


def require(ok):
    if not ok:
        raise ValueError("Not a fresh full desktop pair")


def verify_guest(peer):
    require(peer in ("1", "2") and os.getuid() == os.geteuid() == 0 and platform.machine() == "aarch64")
    require(Path("/proc/device-tree/compatible").read_bytes() == b"linux,dummy-virt\0")
    args = (f"console=ttyAMA0 rdinit=/init akita.lab=virt akita.peer={peer} "
            "net.ifnames=0 panic=0 akita.panel=portrait")
    require(Path("/proc/cmdline").read_text().split() == args.split())
    transport = Path("/run/akita/transport")
    info = transport.lstat()
    require(info.st_mode == stat.S_IFREG | 0o600 and info.st_uid == info.st_gid == 0 and
            info.st_nlink == 1 and transport.resolve(strict=True) == transport and transport.read_bytes() == TRANSPORT)
    for target, fs in ((LIB, b"overlay\n"), (APP, b"overlay\n"), (MARKER, b"tmpfs\n")):
        parent = target.parent
        info = parent.lstat()
        require(parent.resolve(strict=True) == parent and stat.S_ISDIR(info.st_mode) and
                info.st_uid == info.st_gid == 0 and not info.st_mode & 0o022 and not os.path.lexists(target))
        require(subprocess.check_output(["/usr/bin/findmnt", "-n", "-o", "FSTYPE", "--target", parent],
                                        stdin=subprocess.DEVNULL, timeout=4) == fs)


def read_bundle(meta, src):
    rows = json.loads(meta)
    require(type(rows) is list and len(rows) == len(FILES))
    files = {}
    for name, row in zip(FILES, rows):
        require(type(row) is list and len(row) == 2)
        size, digest = row
        limit = 64 << 20 if name == "mm-chat" else 1 << 20
        require(type(size) is int and 0 < size <= limit and type(digest) is str and len(digest) == 64)
        data = src.read(size)
        require(len(data) == size and hashlib.sha256(data).hexdigest() == digest)
        files[name] = data
    require(not src.read(1))
    return files


def put(path, data, mode):
    with path.open("xb") as dest:
        dest.write(data)
        os.fchmod(dest.fileno(), mode)


def handset(command):
    return subprocess.check_output(
        ["/usr/bin/runuser", "-u", "handset", "--", "/usr/bin/env", "-i", "PATH=/usr/bin",
         "HOME=/home/handset", *command], cwd="/", stdin=subprocess.DEVNULL, timeout=10)


def wait_link(peer):
    # systemd and IPv4 SSH can be ready before IPv6 link-local addresses
    # finish duplicate-address detection. Retry only this read-only check.
    check = ("import runpy,sys; "
             "runpy.run_path(sys.argv[1])['check_link'](sys.argv[2])")
    deadline = time.monotonic() + 8
    while True:
        try:
            require(handset(["/usr/bin/python3", "-IB", "-c", check, LIB / "full_pair.py", f"10.77.0.{peer}"]) == b"")
            return
        except subprocess.CalledProcessError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.25)


def install(peer, meta, src):
    os.umask(0o077)
    verify_guest(peer)
    files = read_bundle(meta, src)
    LIB.mkdir()
    for name in FILES[:-1]:
        put(LIB / name, files[name], 0o755 if name == "mm-chat" else 0o644)
    LIB.chmod(0o755)
    put(MARKER, TRANSPORT, 0o444)
    # Never execute the supplied helper as root. Validate as the same account
    # that will run the launcher, including the two adapters and route tables.
    wait_link(peer)
    require(handset([LIB / "mm-chat", "--voice-version"]) == b"1\n")
    put(APP, files[APP.name], 0o644)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(1)
    install(sys.argv[1], sys.argv[2], sys.stdin.buffer)
    sys.stdout.buffer.write(OK)
