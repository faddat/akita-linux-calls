# SPDX-License-Identifier: GPL-2.0-only
"""Read-only transfer-link tests with synthetic procfs, sysfs and configfs trees."""
import gzip
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from compact.desk import link  # noqa: E402


CONFIG = b"""# CONFIG_SCSI_UFSHCD is not set
# CONFIG_PHY_SAMSUNG_UFS is not set
# CONFIG_PCIE_GS201_CP is not set
CONFIG_USB_CONFIGFS_NCM=y
CONFIG_CONFIGFS_FS=y
CONFIG_USB_DWC3=y
"""
MOUNTS = """overlay / overlay rw,lowerdir=/run/akita/lower,upperdir=/run/akita/upper 0 0
tmpfs /run tmpfs rw,nosuid,nodev 0 0
/dev/loop0 /run/akita/lower squashfs ro,nodev 0 0
configfs /sys/kernel/config configfs rw 0 0
"""
ROUTE = "Iface Destination Gateway Flags RefCnt Use Metric Mask MTU Window IRTT\n"
ZERO = "0"*32
V6 = (f"{ZERO} 00 {ZERO} 00 {ZERO} ffffffff 00000001 00000000 00200200 lo\n"
      f"{ZERO[:-1]}1 80 {ZERO} 00 {ZERO} 00000000 00000002 00000000 80200001 lo\n")
GADGET = "sys/kernel/config/usb_gadget/akita"
NET = "sys/class/net"


class DeskLink(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.identity = SimpleNamespace(machine="aarch64", release=link.RELEASE)
        self.enterContext(patch.object(link, "ROOT", self.root))
        self.enterContext(patch.object(os, "uname", return_value=self.identity))
        self.uid = self.enterContext(patch.object(os, "getuid", return_value=0))
        self.euid = self.enterContext(patch.object(os, "geteuid", return_value=0))
        self.enterContext(patch("socket.socket", side_effect=AssertionError("no sockets")))
        self.enterContext(patch("subprocess.Popen", side_effect=AssertionError("no commands")))
        self.owner = 0
        lstat = Path.lstat

        def info(path):
            data = lstat(path)
            return os.stat_result((*data[:4], self.owner, 0, *data[6:]))

        self.enterContext(patch.object(Path, "lstat", info))

    def write(self, name, content, mode=0o600):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content.encode() if isinstance(content, str) else content)
        path.chmod(mode)
        return path

    def fixture(self, mode, peer=1):
        usb = mode == "akita"
        nic = "usb0" if usb else "eth0"
        local = "169.254.42.1" if usb else f"10.77.0.{peer}"
        subnet, prefix = ("169.254.0.0", 16) if usb else ("10.77.0.0", 24)
        dest, mask = ("0000FEA9", "0000FFFF") if usb else ("00004D0A", "00FFFFFF")
        self.write("etc/akita-compact-mode", mode+"\n", 0o444)
        self.write("run/akita/boot-source", "embedded\n")
        self.write("run/akita/model", mode+"\n")
        self.write("proc/self/mounts", MOUNTS)
        self.write("proc/device-tree/compatible", b"google,zuma-akita\0google,zuma\0" if usb else b"linux,dummy-virt\0")
        self.write("proc/cmdline", "rdinit=/init" if usb else
                   f"console=null rdinit=/init akita.lab=virt akita.panel=portrait akita.peer={peer} net.ifnames=0 panic=0")
        (self.root / "sys/block/loop0").mkdir(parents=True)
        self.write(f"{NET}/lo/flags", "0x9")
        self.write(f"{NET}/{nic}/flags", "0x1003")
        self.write(f"proc/sys/net/ipv6/conf/{nic}/disable_ipv6", "1\n")
        self.write("proc/net/route", ROUTE + f"{nic} {dest} 00000000 0001 0 0 0 {mask} 0 0 0\n")
        leaves = (f" |-- {subnet}\n /{prefix} link UNICAST\n |-- {local}\n /32 host LOCAL\n"
                  " |-- 127.0.0.1\n /32 host LOCAL\n")
        self.write("proc/net/fib_trie", "Main:\n"+leaves+"Local:\n"+leaves)
        self.write("proc/net/ipv6_route", V6)
        self.write("proc/net/if_inet6", f"{ZERO[:-1]}1 01 80 10 80 lo\n")
        if not usb:
            self.write(f"{NET}/eth0/address", f"52:54:00:aa:77:0{peer}\n")
            (self.root / NET / "eth0/device").mkdir()
            (self.root / NET / "eth0/device/driver").symlink_to("../drivers/virtio_net")
            return
        self.write("proc/config.gz", gzip.compress(CONFIG))
        platform = self.root / "sys/bus/platform/devices/11210000.usb"
        (platform / "gadget.0").mkdir(parents=True)
        (platform / "dwc3").mkdir()
        (platform / "driver").symlink_to("dwc3")
        controller = self.write("sys/class/udc/11210000.usb/function", "ConfigFS Gadget").parent
        (controller / "device").symlink_to(platform)
        (self.root / NET / "usb0/device").symlink_to(platform / "gadget.0")
        func = self.write(f"{GADGET}/functions/ncm.usb0/ifname", "usb0\n").parent
        self.write(f"{GADGET}/idVendor", "0x1d6b\n")
        self.write(f"{GADGET}/idProduct", "0x0104\n")
        self.write(f"{GADGET}/UDC", "11210000.usb\n")
        setup = self.root / GADGET / "configs/c.1"
        setup.mkdir(parents=True)
        (setup / "ncm.usb0").symlink_to(func)

    def reject(self, mode, changes):
        for name, data in changes:
            path = self.root / name
            original = path.read_bytes()
            with self.subTest(path=name), self.assertRaises(ValueError):
                path.write_bytes(data.encode() if isinstance(data, str) else data)
                link.check(mode)
            path.write_bytes(original)

    def test_usb_before_carrier_and_only_inactive_radios(self):
        self.fixture("akita")
        for name in ("wlan0", "p2p0", "p2p-dev-wlan0", "p2p-wlan0-0"):
            self.write(f"{NET}/{name}/flags", "0x1002")
            self.write(f"{NET}/{name}/operstate", "down\n")
        self.assertEqual(link.check("akita"), ("usb0", "169.254.42.1"))
        self.reject("akita", [(f"{NET}/wlan0/flags", "0x1003"), (f"{NET}/p2p0/operstate", "up")])
        self.write(f"{NET}/eth0/flags", "0")
        with self.assertRaises(ValueError):
            link.check("akita")

    def test_virt_peers_and_optional_readonly_nor(self):
        self.fixture("virt")
        self.assertEqual(link.check("virt"), ("eth0", "10.77.0.1"))
        self.write("sys/block/mtdblock0/ro", "1\n")
        self.write("sys/class/mtd/mtd0/name", "0.flash\n")
        self.assertEqual(link.check("virt"), ("eth0", "10.77.0.1"))
        self.reject("virt", [("sys/block/mtdblock0/ro", "0"), ("sys/class/mtd/mtd0/name", "real"),
                             (f"{NET}/eth0/address", "52:54:00:aa:77:02"),
                             ("proc/cmdline", "akita.lab=virt akita.peer=1"),
                             ("proc/cmdline", "akita.lab=virt akita.panel=portrait akita.peer=1 akita.peer=1")])
        driver = self.root / NET / "eth0/device/driver"
        driver.unlink()
        driver.symlink_to("../drivers/cdc_ncm")
        with self.assertRaises(ValueError):
            link.check("virt")

    def test_wrong_or_extra_routes_and_addresses(self):
        self.fixture("virt", 2)
        self.assertEqual(link.check("virt"), ("eth0", "10.77.0.2"))
        routes = (self.root / "proc/net/route").read_text()
        fib = (self.root / "proc/net/fib_trie").read_text()
        self.reject("virt", [("proc/net/route", routes.replace("00FFFFFF", "0000FFFF")),
                             ("proc/net/route", routes + "eth0 00000000 01004D0A 0003 0 0 0 00000000 0 0 0\n"),
                             ("proc/net/route", routes.replace("eth0", "eth1")),
                             ("proc/net/fib_trie", fib.replace("10.77.0.2", "10.77.0.1")),
                             ("proc/net/fib_trie", fib+" |-- 10.77.0.5\n /32 host LOCAL\n"),
                             ("proc/net/fib_trie", fib+" |-- 0.0.0.0\n /0 universe UNICAST\n"),
                             ("proc/net/ipv6_route", V6.replace("00200200", "00000001")),
                             ("proc/net/if_inet6", f"{ZERO} 02 40 20 80 eth0\n"),
                             ("proc/sys/net/ipv6/conf/eth0/disable_ipv6", "0"), (f"{NET}/eth0/flags", "0")])
        self.write(f"{NET}/wlan0/flags", "0")
        with self.assertRaises(ValueError):
            link.check("virt")

    def test_wrong_boot_identity_storage_kernel_or_permissions(self):
        self.fixture("akita")
        self.reject("akita", [("run/akita/boot-source", "external\n"), ("run/akita/model", "virt\n"),
                              ("proc/device-tree/compatible", b"linux,dummy-virt\0"),
                              ("proc/cmdline", "akita.lab=virt"), ("proc/cmdline", "--"),
                              ("proc/self/mounts", MOUNTS.replace("squashfs ro", "squashfs rw")),
                              ("proc/self/mounts", MOUNTS.replace("/run tmpfs", "/run ext4")),
                              ("proc/config.gz", b"bad"), ("proc/config.gz", gzip.compress(CONFIG+b"CONFIG_SCSI_UFSHCD=y\n"))])
        for field in (self.uid, self.euid):
            field.return_value = 1000
            with self.assertRaises(ValueError):
                link.check("akita")
            field.return_value = 0
        for field, value in (("machine", "x86_64"), ("release", "other")):
            with patch.object(self.identity, field, value), self.assertRaises(ValueError):
                link.check("akita")
        for mode in ("virt", "husky", "", None):
            with self.assertRaises(ValueError):
                link.check(mode)
        with patch.object(self, "owner", 1000), self.assertRaises(ValueError):
            link.check("akita")
        marker = self.root / "etc/akita-compact-mode"
        marker.chmod(0o644)
        with self.assertRaises(ValueError):
            link.check("akita")
        marker.chmod(0o444)
        for name in ("sda", "mtdblock0"):
            (self.root / "sys/block" / name).mkdir()
            with self.assertRaises(ValueError):
                link.check("akita")
            (self.root / "sys/block" / name).rmdir()

    def test_wrong_or_ambiguous_gadget(self):
        self.fixture("akita")
        self.reject("akita", [(f"{GADGET}/UDC", "other"), (f"{GADGET}/functions/ncm.usb0/ifname", "usb1"),
                              (f"{GADGET}/idProduct", "0x0001"), ("sys/class/udc/11210000.usb/function", ""),
                              ("proc/sys/net/ipv6/conf/usb0/disable_ipv6", "0")])
        for name in ("sys/class/udc/other", f"{GADGET}/functions/other", f"{GADGET}/configs/other"):
            (self.root / name).mkdir()
            with self.assertRaises(ValueError):
                link.check("akita")
            (self.root / name).rmdir()
        (self.root / GADGET / "configs/c.1/ncm.usb0").unlink()
        with self.assertRaises(ValueError):
            link.check("akita")

    def test_bound_endpoint_and_direct_peer_policy(self):
        for src in ("169.254.1.0", "169.254.42.2", "169.254.254.255"):
            self.assertTrue(link.allowed("akita", "169.254.42.1", src))
        for src in ("169.254.42.1", "169.254.0.255", "169.254.255.0", "169.254.01.2", "169.254.42.2\n",
                    "10.77.0.254", "::ffff:169.254.42.2", "127.0.0.1", b"169.254.42.2", None):
            self.assertFalse(link.allowed("akita", "169.254.42.1", src))
        for local in ("10.77.0.1", "10.77.0.2"):
            self.assertTrue(link.allowed("virt", local, "10.77.0.254"))
            self.assertFalse(link.allowed("virt", local, "10.77.0.3"))
        self.assertFalse(link.allowed("akita", "0.0.0.0", "169.254.42.2"))
        self.assertFalse(link.allowed("virt", "0.0.0.0", "10.77.0.254"))
        self.assertFalse(link.allowed("husky", "169.254.42.1", "169.254.42.2"))
