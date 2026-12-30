# SPDX-License-Identifier: GPL-2.0-only
"""Stage the original client configuration in the simulator's service directory."""
import os
from pathlib import Path
import sys


def prepare():
    if os.getuid() != 0 or "wlab.virtual=1" not in Path("/proc/cmdline").read_text().split():
        raise ValueError
    if Path("/proc/device-tree/compatible").read_bytes() != b"linux,dummy-virt\0":
        raise ValueError
    sys.path.insert(0, "/usr/local/lib/akita/compact/wlan")
    import akita_wifi as mobile

    work = Path("/run/akita-wlan")
    (work / "empty").mkdir(mode=0o700)
    for name, text in (("NetworkManager.conf", mobile.CONFIG), ("NetworkManager.state", mobile.STATE)):
        with (work / name).open("x") as out:
            out.write(text)


if __name__ == "__main__":
    os.umask(0o077)
    try:
        prepare()
    except Exception:
        raise SystemExit(1)
