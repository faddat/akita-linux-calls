# SPDX-License-Identifier: GPL-2.0-only
"""Pair two isolated Manjaro guests over direct Iroh. Each private key stays in guest RAM."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
import re
import stat

from virtual_tls import GUARD

HERE = Path(__file__).resolve().parent
CODE = HERE.parent / "iroh" / "client"
GUESTS = ("one", "two")
APPS = ("app.py", "session.py", "voice.py", "style.css")
TARGET = "/opt/akita-iroh"

BEGIN = GUARD + r"""
test ! -e /opt/akita-iroh && test ! -L /opt/akita-iroh
test ! -e /run/akita-iroh && test ! -L /run/akita-iroh
test "$(uname -m)" = aarch64
test ! -e /run/akita-tls
test -e /usr/lib/libopus.so.0
test -e /usr/lib/libasound.so.2
install -d -m 755 /opt/akita-iroh
install -d -o handset -g handset -m 700 /run/akita-iroh
"""
GENERATE = GUARD + r"""
test "$(stat -c %u:%a /run/akita-iroh)" = 1000:700
runuser -u handset -- /opt/akita-iroh/akita-iroh keygen --key /run/akita-iroh/secret
test "$(stat -c %u:%a:%s /run/akita-iroh/secret)" = 1000:600:32
"""
INSTALL = GUARD + r"""
read -r peer
test "${#peer}" = 64
case "$peer" in *[!0-9a-f]*) exit 1;; esac
test ! -e /opt/akita-iroh/peer
printf '%s\n' "$peer" > /opt/akita-iroh/peer
chmod 644 /opt/akita-iroh/peer
echo AKITA_IROH_READY
"""


def _file(path, limit):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o022 or not 0 < info.st_size <= limit:
        raise ValueError(f"Expected a trusted regular file: {path.name}")
    return path.read_bytes()


def kit(binary):
    """Accept an explicit locally built Linux ARM64 executable and five fixed launcher files."""
    data = _file(binary, 64 << 20)
    if (data[:6] != b"\x7fELF\x02\x01" or data[18:20] != b"\xb7\x00" or
            not binary.stat().st_mode & stat.S_IXUSR or len(data) < 4096):
        raise ValueError("Build the Linux AArch64 transport before launching the guests")
    return {"akita-iroh": data, "lab-ui": _file(HERE / "lab-ui", 65536),
            **{name: _file(CODE / name, 1 << 20) for name in APPS}}


def _send(ssh, guest, command, data=b""):
    number = GUESTS.index(guest) + 1
    result = ssh(guest, [f"id={number}\n" + command], input=data, timeout=30)
    if result.returncode:
        raise RuntimeError(f"Guest {guest} failed private Iroh setup ({result.returncode})")
    return result.stdout


def provision(files, ssh):
    if set(files) != {"akita-iroh", "lab-ui", *APPS}:
        raise ValueError("Unexpected Iroh kit")
    def stage(guest):
        _send(ssh, guest, BEGIN)
        for name, data in files.items():
            mode = "755" if name in ("lab-ui", "akita-iroh") else "644"
            destination = f"{TARGET}/{name}"
            command = GUARD + f"""
test ! -e {destination} && test ! -L {destination}
cat >{destination}
echo '{sha256(data).hexdigest()}  {destination}' | sha256sum -c - >/dev/null
chmod {mode} {destination}
"""
            _send(ssh, guest, command, data)
        public = _send(ssh, guest, GENERATE)
        if re.fullmatch(rb"[0-9a-f]{64}\n", public) is None:
            raise RuntimeError("Invalid Iroh public endpoint ID")
        return public
    with ThreadPoolExecutor(max_workers=2) as pool:
        ids = list(pool.map(stage, GUESTS))
    if ids[0] == ids[1]:
        raise RuntimeError("Duplicate Iroh identity")
    for guest, peer in zip(GUESTS, reversed(ids)):
        if _send(ssh, guest, INSTALL, peer) != b"AKITA_IROH_READY\n":
            raise RuntimeError("Failed to install expected Iroh peer")
    print("Paired two guest-generated Iroh identities on the private link.", flush=True)
