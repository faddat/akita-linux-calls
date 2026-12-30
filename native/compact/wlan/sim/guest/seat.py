# SPDX-License-Identifier: GPL-2.0-only
"""Exercise the compact Wi-Fi client and chat binary as an active local user."""
import os
from pathlib import Path
import socket
import stat
import subprocess
import sys
import time


KEY = Path("/run/fixture.key")
# NMSettingsConnectionFlags in nm-dbus-interface.h from libnm 1.46.
VOLATILE = 0x04
LEASES = frozenset(f"10.77.8.{index}" for index in range(20, 31))


def require(ok):
    if not ok:
        raise ValueError("Station check failed")


def status(marker):
    print("WL: SEAT_" + marker, flush=True)


def query(*argv):
    return subprocess.check_output(argv, stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                   timeout=5).strip()


def check_seat():
    require(os.getuid() == os.geteuid() == os.getgid() == os.getegid() == 1000)
    require(Path("/proc/device-tree/compatible").read_bytes() == b"linux,dummy-virt\0")
    require("wlab.virtual=1" in Path("/proc/cmdline").read_text().split())
    require(sorted(name for _, name in socket.if_nameindex()) == ["hwsim0", "lo", "wlp1s0"])
    require(Path("/sys/module/mac80211_hwsim").is_dir())
    info = KEY.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_uid == info.st_gid == 1000 and
            stat.S_IMODE(info.st_mode) == 0o400 and info.st_nlink == 1 and info.st_size == 32)
    status("USER")
    for field in ("Active", "Remote"):
        require(query("loginctl", "show-session", "self", "-p", field, "--value") ==
                (b"yes" if field == "Active" else b"no"))
    status("ACTIVE")


def exercise_station(client, exercise):
    manager = client.Manager()
    status("MANAGER")
    networks = manager.networks(True)
    require(len(networks) == 1 and networks[0].ssid == b"MobileLab")
    status("SCAN")
    active = manager.activate(networks[0], KEY.read_text())
    status("CONNECTING")
    ip = manager.wait_connected(active)
    require(ip in LEASES and not query("ip", "route", "show", "default"))
    require(not query("ip", "-6", "route", "show", "default"))
    status("DHCP")
    require(socket.gethostbyname("chat.test") == "10.77.8.1")
    status("DNS")
    settings = client.NM + ".Settings"
    path = manager.get(active, client.ACTIVE, "Connection")
    require(manager.get(path, settings + ".Connection", "Flags") & VOLATILE)
    status("VOLATILE")
    exercise(ip, status)
    manager.call(client.ROOT, client.NM, "DeactivateConnection", manager.V("(o)", (active,)))
    for _ in range(24):
        paths, = manager.call(client.ROOT + "/Settings", settings, "ListConnections")
        if path not in paths and not manager.address():
            status("RETIRED")
            return
        time.sleep(.35)
    raise TimeoutError


def main():
    check_seat()
    sys.path.insert(0, "/usr/local/lib/akita/compact/wlan")
    sys.path.insert(0, "/opt/wlab")
    import client
    from conversation import exercise

    exercise_station(client, exercise)
    status("SUCCESS")


if __name__ == "__main__":
    os.umask(0o077)
    try:
        main()
    except Exception:
        status("FAIL")
        raise SystemExit(1)
