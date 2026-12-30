# SPDX-License-Identifier: GPL-2.0-only
"""Test the optional compact NCM helper using synthetic guest files only."""

import gzip
from importlib.util import module_from_spec, spec_from_file_location
import os
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch


NATIVE = Path(__file__).resolve().parents[1]
SPEC = spec_from_file_location("compact_ncm", NATIVE / "compact/ncm.py")
ncm = module_from_spec(SPEC)
SPEC.loader.exec_module(ncm)

CONFIG = b"""# CONFIG_SCSI_UFSHCD is not set
# CONFIG_PHY_SAMSUNG_UFS is not set
# CONFIG_PCIE_GS201_CP is not set
CONFIG_USB_CONFIGFS_NCM=y
CONFIG_CONFIGFS_FS=y
CONFIG_USB_DWC3=y
"""
MOUNTS = """overlay / overlay rw,lowerdir=/run/akita/lower,upperdir=/run/akita/upper 0 0
tmpfs /run tmpfs rw,nosuid 0 0
/dev/loop0 /run/akita/lower squashfs ro,nodev 0 0
configfs /sys/kernel/config configfs rw 0 0
"""


class CompactNCM(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.gadgets = self.root / "sys/kernel/config/usb_gadget"
        self.g = self.gadgets / "akita"
        self.controllers = self.root / "sys/class/udc"
        self.udc = self.controllers / "11210000.usb"
        self.platform = self.root / "sys/bus/platform/devices/11210000.usb"
        self.usb = self.root / "sys/class/net/usb0"
        self.disable = self.root / "proc/sys/net/ipv6/conf/usb0/disable_ipv6"
        for directory in (self.gadgets, self.udc, self.platform, self.usb.parent, self.disable.parent,
                          self.root / "sys/block/loop0", self.root / "sys/bus/platform/drivers/dwc3"):
            directory.mkdir(parents=True)
        (self.platform / "driver").symlink_to(self.root / "sys/bus/platform/drivers/dwc3")
        (self.udc / "device").symlink_to(self.platform)
        (self.udc / "function").touch()
        for name, data in {
            "run/akita/boot-source": b"embedded\n", "run/akita/model": b"akita\n",
            "etc/akita-compact-mode": b"akita\n", "proc/cmdline": b"rdinit=/init",
            "proc/device-tree/compatible": b"google,zuma-akita\0google,zuma\0",
            "proc/self/mounts": MOUNTS.encode(), "proc/config.gz": gzip.compress(CONFIG),
        }.items():
            p = self.root / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(data)
        self.calls = []
        self.attrs = []
        self.removed = []
        self.fault = None
        self.identity = SimpleNamespace(machine="aarch64", release=ncm.RELEASE)
        mode = self.root / "etc/akita-compact-mode"
        mode.chmod(0o444)
        original_stat = Path.stat

        def fixture_stat(path, *args, **kwargs):
            data = original_stat(path, *args, **kwargs)
            return os.stat_result((*data[:4], 0, 0, *data[6:])) if path == mode else data

        for mock in (patch.object(Path, "stat", fixture_stat),
                     patch.object(ncm.os, "geteuid", return_value=0),
                     patch.object(ncm.os, "uname", return_value=self.identity),
                     patch.object(ncm.subprocess, "run", side_effect=AssertionError("No external commands")),
                     patch.object(ncm.time, "sleep")):
            mock.start()
            self.addCleanup(mock.stop)

    def exercise(self):
        # Configfs supplies default subgroups and attributes when creating a
        # gadget. Simulate their lifecycle but let the helper remove its own link.
        mkdir, rmdir = Path.mkdir, Path.rmdir
        defaults = {self.g: ["strings", "configs", "functions"], self.g / "configs/c.1": ["strings"]}

        def create(path, *args, **kwargs):
            mkdir(path, *args, **kwargs)
            for child in defaults.get(path, []):
                mkdir(path / child)
            if path == self.g:
                (path / "UDC").touch()

        def remove(path):
            self.assertTrue(path == self.g or path.is_relative_to(self.g))
            for child in defaults.get(path, []):
                rmdir(path / child)
            for file in path.iterdir():
                if file.is_file() and not file.is_symlink():
                    file.unlink()
            rmdir(path)
            self.removed.append(path)

        def attribute(path, value):
            self.assertTrue(path.is_relative_to(self.g) or path == self.disable)
            self.attrs.append((path, value))
            if self.fault == "attribute" and path.name == "idProduct":
                raise OSError
            path.write_text(value + "\n")
            if path == self.g / "UDC" and value:
                self.assertEqual((self.g / ncm.LINK).resolve(), self.g / ncm.FUNCTION)
                mkdir(self.usb)
                parent = self.platform if self.fault != "wrong-parent" else self.root
                dev = parent / "gadget.0"
                mkdir(dev)
                (self.usb / "device").symlink_to(dev)
                (self.usb / "flags").write_text("0x1002")
                (self.g / ncm.FUNCTION / "ifname").write_text(
                    "other" if self.fault == "wrong-ifname" else "usb0")

        with (patch.object(Path, "mkdir", create), patch.object(Path, "rmdir", remove),
              patch.object(ncm, "write_attr", attribute)):
            ncm.configure(self.root, self.fake_ip)

    def fake_ip(self, *args):
        self.calls.append(args)
        if args == ("-o", "-4", "addr", "show", "to", "169.254.42.1/32"):
            return "169.254.42.1/16" if self.fault == "duplicate" else ""
        if args in (("-4", "route", "show", "table", "all", "default"),
                    ("-6", "route", "show", "table", "all", "default")):
            if self.fault == args[0] or (self.fault == "late-route" and self.usb.is_dir()):
                return "default via 192.0.2.1"
            return ""
        if args == ("-o", "addr", "show", "dev", "usb0"):
            return "inet 192.0.2.1/24" if self.fault == "address" else ""
        if args == ("-4", "address", "add", "169.254.42.1/16", "dev", "usb0"):
            self.assertEqual(self.disable.read_text(), "1\n")
            return ""
        if args == ("link", "set", "dev", "usb0", "up"):
            if self.fault == "timeout":
                raise subprocess.TimeoutExpired("fixture", 2)
            (self.usb / "flags").write_text("0x1003")
            return ""
        if args == ("-o", "-4", "addr", "show", "dev", "usb0"):
            return "2: usb0 inet 169.254.42.1/16 scope global usb0"
        self.fail(f"Unexpected IP operation {args}")

    def test_no_host_or_carrier_needed(self):
        self.exercise()
        self.assertEqual((self.g / "UDC").read_text(), "11210000.usb\n")
        self.assertEqual([v for _, v in self.attrs],
                         ["0x1d6b", "0x0104", "Linux", "akita RAM lab", "CDC NCM", "11210000.usb", "1"])
        self.assertEqual([p.name for p in (self.g / "functions").iterdir()], ["ncm.usb0"])
        self.assertFalse((self.usb / "carrier").exists())
        self.assertEqual(len([a for a in self.calls if "add" in a]), 1)

    def test_wrong_boot_or_mount_rejected_before_writes(self):
        for name, data in (
            ("run/akita/boot-source", b"external\n"), ("run/akita/model", b"virt\n"),
            ("etc/akita-compact-mode", b"virt\n"), ("proc/device-tree/compatible", b"google,zuma-husky\0"),
            ("proc/cmdline", b"akita.peer=1"), ("proc/self/mounts", MOUNTS.replace("configfs", "tmpfs").encode()),
            ("proc/config.gz", gzip.compress(CONFIG.replace(b"# CONFIG_SCSI_UFSHCD is not set",
                                                         b"CONFIG_SCSI_UFSHCD=y"))),
        ):
            with self.subTest(name=name):
                p = self.root / name
                old = p.read_bytes()
                p.chmod(0o600)
                p.write_bytes(data)
                p.chmod(0o444)
                with self.assertRaises(ncm.Refused):
                    self.exercise()
                p.chmod(0o600)
                p.write_bytes(old)
                p.chmod(0o444)
        self.identity.release = "other"
        with self.assertRaises(ncm.Refused):
            self.exercise()
        self.assertEqual(self.calls + self.attrs + self.removed, [])

    def test_other_objects_are_never_reused_or_removed(self):
        for foreign in (self.root / "sys/block/sda", self.controllers / "dummy_udc.0",
                        self.gadgets / "other", self.g, self.usb):
            with self.subTest(path=foreign.name):
                foreign.mkdir()
                with self.assertRaises(ncm.Refused):
                    self.exercise()
                self.assertTrue(foreign.is_dir())
                foreign.rmdir()
        (self.udc / "function").write_text("already in use")
        with self.assertRaises(ncm.Refused):
            self.exercise()
        self.assertFalse(self.attrs or self.removed)

    def test_bounded_missing_controller(self):
        self.udc.rename(self.root / "hidden")
        with self.assertRaises(ncm.Refused):
            self.exercise()
        self.assertEqual(ncm.time.sleep.call_count, 20)
        self.assertFalse(self.attrs or self.removed)

    def test_initial_default_route_refused(self):
        for version in ("-4", "-6", "duplicate"):
            self.fault = version
            with self.assertRaises(ncm.Refused):
                self.exercise()
        self.assertFalse(self.attrs or self.removed)

    def test_writable_mode_marker_refused(self):
        (self.root / "etc/akita-compact-mode").chmod(0o644)
        with self.assertRaises(ncm.Refused):
            self.exercise()
        self.assertEqual(self.calls + self.attrs, [])

    def test_unexpected_interface_name_unbinds(self):
        self.fault = "wrong-ifname"
        with self.assertRaises(ncm.Refused):
            self.exercise()
        self.assertEqual(self.attrs[-1], (self.g / "UDC", ""))
        self.assertNotIn(self.disable, [p for p, _ in self.attrs])

    def test_mid_setup_removes_only_own_nodes(self):
        self.fault = "attribute"
        with self.assertRaises(OSError):
            self.exercise()
        self.assertFalse(self.g.exists())
        self.assertEqual(self.removed[-1], self.g)

    def test_disjoint_interface_refused(self):
        self.fault = "wrong-parent"
        with self.assertRaises(ncm.Refused):
            self.exercise()
        self.assertNotIn(self.disable, [p for p, _ in self.attrs])
        self.assertEqual(self.attrs[-1], (self.g / "UDC", ""))
        self.assertFalse(self.g.exists())

    def test_preassigned_address_refused(self):
        self.fault = "address"
        with self.assertRaises(ncm.Refused):
            self.exercise()
        self.assertFalse(any("add" in cmd for cmd in self.calls))
        self.assertFalse(self.g.exists())

    def test_late_gateway_unbinds(self):
        self.fault = "late-route"
        with self.assertRaises(ncm.Refused):
            self.exercise()
        self.assertEqual(self.attrs[-1], (self.g / "UDC", ""))
        self.assertFalse(self.g.exists())

    def test_timeout_unbinds(self):
        self.fault = "timeout"
        with self.assertRaises(subprocess.TimeoutExpired):
            self.exercise()
        self.assertEqual(self.attrs[-1], (self.g / "UDC", ""))
        self.assertFalse(self.g.exists())

    def test_no_arguments(self):
        with patch.object(ncm.sys, "argv", ["ncm.py", "--override"]):
            self.assertEqual(ncm.main(), 2)


if __name__ == "__main__":
    unittest.main()
