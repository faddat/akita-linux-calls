#!/usr/bin/python3 -IB
# SPDX-License-Identifier: GPL-2.0-only
"""Optional USB-only link for an embedded Akita RAM boot. No host is required."""

import gzip
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time


RELEASE = "7.3.0-rc6-akita-lab2-03014b76-display330-tmu"
UDC = "11210000.usb"
ADDRESS = "169.254.42.1/16"
CONFIGFS = "sys/kernel/config"
FUNCTION = "functions/ncm.usb0"
LINK = "configs/c.1/ncm.usb0"


class Refused(Exception):
    pass


def require(ok, reason):
    if not ok:
        raise Refused(reason)


def ip(*args):
    return subprocess.run(["/usr/bin/ip", *args], check=True, timeout=2, text=True,
                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          env={"LC_ALL": "C", "PATH": "/usr/bin"}).stdout.strip()


def no_gateway(run):
    for family in ("-4", "-6"):
        require(not run(family, "route", "show", "table", "all", "default"), "unexpected default route")


def boot(root):
    require(os.geteuid() == 0 and os.uname().machine == "aarch64"
            and os.uname().release == RELEASE, "wrong kernel or user")
    for name, expected in (("run/akita/boot-source", b"embedded"), ("run/akita/model", b"akita"),
                           ("etc/akita-compact-mode", b"akita")):
        path = root / name
        require(path.is_file() and path.resolve() == path and path.read_bytes() == expected + b"\n",
                "wrong compact profile")
    mode = (root / "etc/akita-compact-mode").stat()
    require(mode.st_uid == mode.st_gid == 0 and mode.st_mode & 0o7777 == 0o444, "unsafe mode marker")
    require((root / "proc/device-tree/compatible").read_bytes() == b"google,zuma-akita\0google,zuma\0"
            and not any(flag.startswith(("akita.lab", "akita.panel", "akita.peer")) or flag == "--"
                        for flag in (root / "proc/cmdline").read_text().split()), "wrong board or boot flags")
    with gzip.open(root / "proc/config.gz", "rt") as stream:
        config = set(stream.read().splitlines())
    require(not any(line.startswith(("CONFIG_SCSI_UFS", "CONFIG_PHY_SAMSUNG_UFS=", "CONFIG_PCIE_GS201_CP="))
                    for line in config)
            and {"# CONFIG_SCSI_UFSHCD is not set", "# CONFIG_PHY_SAMSUNG_UFS is not set",
             "# CONFIG_PCIE_GS201_CP is not set", "CONFIG_USB_CONFIGFS_NCM=y",
             "CONFIG_CONFIGFS_FS=y", "CONFIG_USB_DWC3=y"} <= config, "unexpected kernel configuration")
    mounts = [line.split() for line in (root / "proc/self/mounts").read_text().splitlines()]
    for point, fs, options in (("/", "overlay", {"upperdir=/run/akita/upper", "lowerdir=/run/akita/lower"}),
                               ("/run", "tmpfs", {"rw"}), ("/run/akita/lower", "squashfs", {"ro"}),
                               ("/sys/kernel/config", "configfs", {"rw"})):
        found = [m for m in mounts if m[1] == point]
        require(len(found) == 1 and found[0][2] == fs and options <= set(found[0][3].split(",")),
                "missing RAM or configfs mount")
    require(not any(m[1].startswith("/sys/kernel/config/") for m in mounts), "nested configfs mount")
    require(all(re.fullmatch(r"(?:ram|loop|zram)[0-9]+", p.name)
                for p in (root / "sys/block").iterdir()), "unexpected storage")


def controller(root):
    directory = root / "sys/class/udc"
    for _ in range(20):
        if directory.is_dir() and any(directory.iterdir()):
            break
        time.sleep(0.2)
    require(directory.is_dir() and list(directory.iterdir()) == [directory / UDC], "expected one Akita UDC")
    platform = (root / "sys/bus/platform/devices" / UDC).resolve(strict=True)
    require(platform.name == UDC and (platform / "driver").resolve(strict=True).name == "dwc3"
            and (directory / UDC / "device").resolve(strict=True) == platform
            and not (directory / UDC / "function").read_text().strip(), "unexpected or occupied UDC")
    return platform


def write_attr(path, value):
    # Configfs, sysfs and procfs supply the attributes. Never create regular files.
    data = (value + "\n").encode("ascii")
    fd = os.open(path, os.O_WRONLY | os.O_NOFOLLOW)
    try:
        require(os.write(fd, data) == len(data), "short attribute write")
    finally:
        os.close(fd)


def configure(root, run):
    boot(root)
    gadgets = root / CONFIGFS / "usb_gadget"
    gadget = gadgets / "akita"
    usb = root / "sys/class/net/usb0"
    require(gadgets.resolve(strict=True) == gadgets and not any(gadgets.iterdir())
            and not os.path.lexists(usb), "gadget or usb0 already exists")
    no_gateway(run)
    require(not run("-o", "-4", "addr", "show", "to", "169.254.42.1/32"), "address in use")
    platform = controller(root)
    created = []
    try:
        # Match native/init. The kernel chooses both Ethernet addresses.
        for name in ("", "strings/0x409", "configs/c.1", "configs/c.1/strings/0x409", FUNCTION):
            target = gadget / name
            target.mkdir()
            created.append(target)
        for name, value in (("idVendor", "0x1d6b"), ("idProduct", "0x0104"),
                            ("strings/0x409/manufacturer", "Linux"),
                            ("strings/0x409/product", "akita RAM lab"),
                            ("configs/c.1/strings/0x409/configuration", "CDC NCM")):
            write_attr(gadget / name, value)
        (gadget / LINK).symlink_to(gadget / FUNCTION)
        created.append(gadget / LINK)
        require(list(gadgets.iterdir()) == [gadget] and controller(root) == platform
                and not os.path.lexists(usb), "USB state changed")
        write_attr(gadget / "UDC", UDC)
        # NCM registers its netdev on gadget bind, before a host opens the link.
        require((gadget / "UDC").read_text().strip() == UDC
                and (gadget / FUNCTION / "ifname").read_text().strip() == "usb0"
                and (usb / "device").resolve(strict=True).parent == platform
                and not (int((usb / "flags").read_text(), 0) & 1)
                and not run("-o", "addr", "show", "dev", "usb0"), "unexpected USB interface")
        # Only this disposable interface. No IPv6 router advertisements or DHCP.
        disable = root / "proc/sys/net/ipv6/conf/usb0/disable_ipv6"
        write_attr(disable, "1")
        require(disable.read_text().strip() == "1", "IPv6 could not be disabled")
        run("-4", "address", "add", ADDRESS, "dev", "usb0")
        run("link", "set", "dev", "usb0", "up")
        addresses = run("-o", "-4", "addr", "show", "dev", "usb0").splitlines()
        require(len(addresses) == 1 and ADDRESS in addresses[0].split()
                and int((usb / "flags").read_text(), 0) & 1, "USB address or link unavailable")
        no_gateway(run)
    except BaseException:
        # Unbinding and dropping our function unregisters its netdev and routes.
        # Never recurse into configfs, unmount it or touch a pre-existing gadget.
        failed = False
        if created:
            try:
                if (gadget / "UDC").read_text().strip() == UDC:
                    write_attr(gadget / "UDC", "")
            except (OSError, Refused):
                failed = True
        for path in reversed(created):
            try:
                if path == gadget / LINK:
                    path.unlink()
                else:
                    path.rmdir()
            except OSError:
                failed = True
        require(not failed, "incomplete cleanup")
        raise


def interrupted(_signum, _frame):
    raise Refused("interrupted")


def main():
    if len(sys.argv) != 1:
        return 2
    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP, signal.SIGALRM):
        signal.signal(sig, interrupted)
    signal.alarm(15)
    try:
        configure(Path("/"), ip)
    except (Refused, OSError, ValueError, EOFError, subprocess.SubprocessError):
        print("Akita compact NCM unavailable", file=sys.stderr)
        return 1
    finally:
        signal.alarm(0)
    print("Akita compact NCM ready")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
