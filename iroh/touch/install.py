# SPDX-License-Identifier: GPL-2.0-only
"""Install only the fixed USB test files in the running Akita RAM overlay.

The Mac feeds this program from a private checkout to the already pinned
root SSH session after the normal Akita report checks. No tar extraction.
"""

import base64
import hashlib
import json
import os
from pathlib import Path
import stat
import sys

ROOT = Path("/usr/local/lib/akita/iroh-check")
DESKTOP = Path("/usr/share/applications/org.akita.IrohCheck.desktop")
SOURCES = ("app.py", "launch.py", "pair.py", "synthetic.py", "style.css", "iroh-check.svg")
FILES = (*SOURCES, "synthetic.pcm", DESKTOP.name)


def check(ok):
    if not ok:
        raise ValueError("Unexpected Iroh Check package or destination")


def parse_pairs(pairs):
    check(len(dict(pairs)) == len(pairs))
    return dict(pairs)


def parse(data):
    check(len(data) <= 400000)
    bundle = json.loads(data, object_pairs_hook=parse_pairs)
    check(isinstance(bundle, dict) and set(bundle) == set(FILES))
    files = {name: base64.b64decode(bundle[name], validate=True) for name in FILES}
    check(len(files["synthetic.pcm"]) == 160000 and all(files.values()))
    return files


def secure_dir(path):
    s = path.lstat()
    check(stat.S_ISDIR(s.st_mode) and s.st_uid == 0 and not s.st_mode & 0o022)


def install(files):
    check(os.geteuid() == 0 and Path("/run/akita/seat-started").is_dir())
    check(Path("/run/akita/transport").read_text().strip() == "akita usb0 169.254.42.1")
    # Re-pairing must never replace another package or modify a previous
    # version. Refuse any collision before creating a directory or file.
    for parent in (*ROOT.parents, *DESKTOP.parents):
        secure_dir(parent)
    if os.path.lexists(ROOT):
        secure_dir(ROOT)
        check({p.name for p in ROOT.iterdir()} <= set(FILES) - {DESKTOP.name})
    pending = []
    for name, data in files.items():
        path = DESKTOP if name == DESKTOP.name else ROOT / name
        if not os.path.lexists(path):
            pending.append((path, data))
            continue
        s = path.lstat()
        check(stat.S_ISREG(s.st_mode) and s.st_uid == 0 and s.st_nlink == 1
              and stat.S_IMODE(s.st_mode) == 0o644 and s.st_size == len(data)
              and path.read_bytes() == data)
    os.umask(0o022)
    ROOT.mkdir(mode=0o755, exist_ok=True)
    for path, data in pending:
        with path.open("xb") as stream:
            stream.write(data)


if __name__ == "__main__":
    payload = sys.stdin.buffer.read(400001)
    check(len(sys.argv) == 2 and hashlib.sha256(payload).hexdigest() == sys.argv[1])
    install(parse(payload))
