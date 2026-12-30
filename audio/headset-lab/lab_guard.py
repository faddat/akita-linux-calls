# SPDX-License-Identifier: GPL-2.0-only
"""Keep all controller and audio operations inside our disposable QEMU guest."""
from pathlib import Path
import os
import platform
import re

# Deterministic addresses allocated by btvirt's private UNIX server to its
# first two clients. These values never come from discovery or user input.
AG = "00:AA:01:00:00:42"
HF = "00:AA:01:01:00:42"
COMMAND = "console=ttyAMA0 rdinit=/init mm.headset=1 loglevel=3 panic=0"
BUS = "unix:path=/run/dbus/system_bus_socket"


def require(condition):
    if not condition:
        raise OSError("Refusing to use a device outside the virtual headset lab")


def in_guest():
    require(platform.system() == "Linux" and platform.machine() == "aarch64" and os.geteuid() == 0)
    require(Path("/proc/device-tree/compatible").read_bytes() == b"linux,dummy-virt\x00")
    require(Path("/proc/cmdline").read_text().strip() == COMMAND)
    require(Path("/etc/hfp-release").read_text().strip() == platform.release())
    require(os.environ.get("DBUS_SYSTEM_BUS_ADDRESS") == BUS and Path("/run/hfp").is_dir())
    require(os.listdir("/sys/class/net") == ["lo"])
    for path in ("/sys/class/ieee80211", "/dev/snd"):
        require(not os.path.lexists(path))
    for disk in Path("/sys/block").iterdir():
        if disk.name == "mtdblock0":
            require((disk / "ro").read_text().strip() == "1")
        else:
            require(re.fullmatch(r"(loop|ram|zram)[0-9]+", disk.name))
    for path in Path("/sys/bus/pci/devices").glob("*/class"):
        require(not path.read_text().startswith(("0x01", "0x02", "0x04", "0x0c03", "0x0d")))
    return True


def isolated_pair(hf, ag):
    in_guest()
    require((hf, ag) == (HF, AG))
    controllers = Path("/sys/class/bluetooth")
    require({dev.name for dev in controllers.iterdir() if re.fullmatch(r"hci\d+", dev.name)}
            == {"hci0", "hci1"})
    for name in ("hci0", "hci1"):
        dev = (controllers / name).resolve(strict=True)
        require(dev.is_relative_to("/sys/devices/virtual") and dev.name == name)
    require(Path("/run/hfp/bt-server-bredrle").is_socket())
    return True
