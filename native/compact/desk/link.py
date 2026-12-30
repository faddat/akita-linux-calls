# SPDX-License-Identifier: GPL-2.0-only
"""Read-only checks for one app pack upload into an embedded compact RAM boot."""
import gzip
from ipaddress import IPv4Address, IPv4Network
import os
from pathlib import Path
import re
import stat
import zlib


ROOT = Path("/")
RELEASE = "7.3.0-rc6-akita-lab2-03014b76-display330-tmu"
UDC = "11210000.usb"
USB = "169.254.42.1"


def allowed(mode: str, local: str, remote: str) -> bool:
    """Check the actual IPv4 endpoints. This does not authenticate the sender."""
    if any(type(item) is not str for item in (mode, local, remote)):
        return False
    if mode == "virt":
        return local in ("10.77.0.1", "10.77.0.2") and remote == "10.77.0.254"
    if mode != "akita" or local != USB or remote == local:
        return False
    try:
        octets = IPv4Address(remote).packed
    except ValueError:
        return False
    return octets[:2] == b"\xa9\xfe" and 1 <= octets[2] <= 254


def _require(ok):
    if not ok:
        raise ValueError


def _text(name):
    return (ROOT / name).read_text(encoding="ascii").strip()


def _boot(mode):
    kernel = os.uname()
    _require(os.getuid() == os.geteuid() == 0 and kernel.machine == "aarch64" and kernel.release == RELEASE)
    for name, value, permissions in (("etc/akita-compact-mode", mode, 0o444),
                                     ("run/akita/boot-source", "embedded", 0o600),
                                     ("run/akita/model", mode, 0o600)):
        path = ROOT / name
        info = path.lstat()
        _require(info.st_uid == info.st_gid == 0 and info.st_mode == stat.S_IFREG | permissions
                 and info.st_nlink == 1 and path.resolve(strict=True) == path
                 and path.read_bytes() == (value + "\n").encode())
    mounts = [line.split() for line in _text("proc/self/mounts").splitlines()]
    required = {"/": ("overlay", {"rw", "upperdir=/run/akita/upper", "lowerdir=/run/akita/lower"}),
                "/run": ("tmpfs", {"rw"}), "/run/akita/lower": ("squashfs", {"ro"})}
    if mode == "akita":
        required["/sys/kernel/config"] = ("configfs", {"rw"})
    for point, (kind, options) in required.items():
        entry, = [row for row in mounts if row[1] == point]
        _require(entry[2] == kind and options <= set(entry[3].split(",")))
    _require(not any(row[1] == "/run/akita" or row[1].startswith("/sys/kernel/config/") for row in mounts))
    for dev in (ROOT / "sys/block").iterdir():
        if mode == "virt" and dev.name == "mtdblock0":
            _require(_text("sys/class/mtd/mtd0/name") == "0.flash" and _text(dev / "ro") == "1")
        else:
            _require(re.fullmatch(r"(?:ram|loop|zram)[0-9]+", dev.name))

    board = (ROOT / "proc/device-tree/compatible").read_bytes()
    args = _text("proc/cmdline").split()
    flags = sorted(arg for arg in args if arg.startswith(("akita.lab", "akita.peer", "akita.panel")))
    _require("--" not in args)
    if mode == "akita":
        _require(board == b"google,zuma-akita\0google,zuma\0" and not flags)
        return "usb0", USB, 16
    _require(board == b"linux,dummy-virt\0" and len(flags) == 3
             and flags[:2] == ["akita.lab=virt", "akita.panel=portrait"]
             and flags[2] in ("akita.peer=1", "akita.peer=2"))
    peer = flags[2][-1]
    nic = ROOT / "sys/class/net/eth0"
    _require((nic / "device/driver").readlink().name == "virtio_net"
             and _text(nic / "address") == f"52:54:00:aa:77:0{peer}")
    return "eth0", f"10.77.0.{peer}", 24


def _ncm():
    with gzip.open(ROOT / "proc/config.gz", "rt", encoding="utf-8") as stream:
        config = set(stream.read().splitlines())
    _require({"# CONFIG_SCSI_UFSHCD is not set", "# CONFIG_PHY_SAMSUNG_UFS is not set",
              "# CONFIG_PCIE_GS201_CP is not set", "CONFIG_USB_CONFIGFS_NCM=y",
              "CONFIG_CONFIGFS_FS=y", "CONFIG_USB_DWC3=y"} <= config
             and not any(row.startswith(("CONFIG_SCSI_UFS", "CONFIG_PHY_SAMSUNG_UFS=",
                                         "CONFIG_PCIE_GS201_CP=", "CONFIG_EXYNOS_MODEM_IF=")) for row in config))
    controller = ROOT / "sys/class/udc" / UDC
    platform = (ROOT / "sys/bus/platform/devices" / UDC).resolve(strict=True)
    gadget = ROOT / "sys/kernel/config/usb_gadget/akita"
    function = gadget / "functions/ncm.usb0"
    setup = gadget / "configs/c.1"
    for path in (controller, gadget, function, setup):
        _require(list(path.parent.iterdir()) == [path])
    _require(platform.name == UDC and (platform / "driver").resolve(strict=True).name == "dwc3"
             and (controller / "device").resolve(strict=True) == platform and _text(controller / "function")
             and (ROOT / "sys/class/net/usb0/device").resolve(strict=True).parent == platform)
    _require(function.resolve(strict=True) == function and setup.resolve(strict=True) == setup
             and [p for p in setup.iterdir() if p.is_symlink()] == [setup / "ncm.usb0"]
             and (setup / "ncm.usb0").resolve(strict=True) == function
             and _text(gadget / "UDC") == UDC and _text(function / "ifname") == "usb0"
             and _text(gadget / "idVendor") == "0x1d6b" and _text(gadget / "idProduct") == "0x0104")


def _network(interface, address, prefix):
    net = ROOT / "sys/class/net"
    names = {entry.name for entry in net.iterdir()}
    _require({"lo", interface} <= names and int(_text(net / interface / "flags"), 0) & 1
             and _text(f"proc/sys/net/ipv6/conf/{interface}/disable_ipv6") == "1")
    for other in names - {"lo", interface}:
        _require(interface == "usb0" and re.fullmatch(r"wlan0|p2p(?:[0-9]+|-dev-wlan0|-wlan0-[0-9]+)", other)
                 and not int(_text(net / other / "flags"), 0) & 1 and _text(net / other / "operstate") == "down")

    # Only one connected subnet. The local FIB also reveals aliases, host
    # routes and alternate default routes which /proc/net/route can omit.
    subnet = IPv4Network(f"{address}/{prefix}", strict=False)
    header, row = [line.split() for line in _text("proc/net/route").splitlines()]
    _require(header[:2] == ["Iface", "Destination"] and len(row) == 11 and row[0] == interface
             and row[1:4] == [subnet.network_address.packed[::-1].hex().upper(), "00000000", "0001"]
             and row[7] == subnet.netmask.packed[::-1].hex().upper())
    expected = {(address, "/32 host LOCAL"), (str(subnet.network_address), f"/{prefix} link UNICAST"),
                ("127.0.0.1", "/32 host LOCAL")}
    permitted = expected | {("127.0.0.0", "/8 host LOCAL"), ("127.255.255.255", "/32 link BROADCAST"),
                            (str(subnet.broadcast_address), "/32 link BROADCAST")}
    found = set()
    leaf = None
    for line in _text("proc/net/fib_trie").splitlines():
        line = line.strip()
        if line.startswith("|-- "):
            leaf = line[4:]
        elif line.startswith("/"):
            _require((leaf, line) in permitted)
            found.add((leaf, line))
        else:
            _require(line in ("Main:", "Local:") or line.startswith("+-- "))
            leaf = None
    _require(expected <= found)
    zero = "0" * 32
    loop = zero[:-1] + "1"
    for line in _text("proc/net/if_inet6").splitlines():
        fields = line.split()
        _require(len(fields) == 6 and fields[0] == loop and fields[5] == "lo")
    for line in _text("proc/net/ipv6_route").splitlines():
        fields = line.split()
        _require(len(fields) == 10 and fields[-1] == "lo" and fields[2:5] == [zero, "00", zero])
        # The kernel's unreachable null routes on lo are not usable defaults.
        _require(fields[:2] == [loop, "80"] or (fields[:2] == [zero, "00"] and fields[8] == "00200200"))


def check(mode: str) -> tuple[str, str]:
    """Recheck before accepting a transfer. Never open sockets or configure a link."""
    try:
        _require(type(mode) is str and mode in ("akita", "virt"))
        interface, address, prefix = _boot(mode)
        if mode == "akita":
            _ncm()
        _network(interface, address, prefix)
        return interface, address
    except (OSError, ValueError, EOFError, IndexError, RuntimeError, zlib.error):
        raise ValueError("Embedded app transfer link unavailable") from None
