# SPDX-License-Identifier: GPL-2.0-only
"""Synthetic RAM lab only. Block every subprocess, including read-only commands."""

import gzip
import hashlib
from importlib.util import module_from_spec, spec_from_file_location
import os
from pathlib import Path
import runpy
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
spec = spec_from_file_location("mobile_wifi", HERE / "mobile/akita_wifi.py")
wifi = module_from_spec(spec)
spec.loader.exec_module(wifi)


class Fixture(unittest.TestCase):
    def write(self, name, data=b""):
        path = self.session.path(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data if isinstance(data, bytes) else data.encode())
        return path

    def directory(self, name):
        path = self.session.path(name)
        path.mkdir(parents=True, exist_ok=True)
        return path

    def link(self, name, target):
        path = self.session.path(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.symlink_to(target)
        return path

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.session = wifi.Session(Path(directory.name).resolve(), self.fake)
        self.commands = []
        self.modifications = []
        self.active = {"phosh.service", "akita-access.service"}
        self.usb_managed = False
        self.usb_dns = ""
        self.route = ""
        self.fail_start = False
        self.fail_stop = False
        self.injection = None
        self.user = "handset P"
        real_stat = Path.stat

        def stat_as_fixture_root(path, *args, **kwargs):
            actual = real_stat(path, *args, **kwargs)
            if path != self.session.path(wifi.WORK):
                return actual
            return os.stat_result((*actual[:4], 0, *actual[5:]))

        self.proc = patch.object(wifi.subprocess, "run", side_effect=AssertionError("No external tools"))
        for p in (self.proc, patch.object(Path, "stat", stat_as_fixture_root),
                  patch.object(wifi.os, "geteuid", return_value=0),
                  patch.object(wifi.os, "uname", return_value=SimpleNamespace(machine="aarch64", release=wifi.RELEASE)),
                  patch.object(wifi.time, "sleep"),
                  patch.dict(os.environ, {"SSH_CONNECTION": "169.254.42.2 42222 169.254.42.1 2223"}, clear=True)):
            p.start()
            self.addCleanup(p.stop)
        self.write("/proc/device-tree/compatible", b"google,zuma-akita\0google,zuma\0")
        self.write("/proc/cmdline", "rdinit=/init")
        self.write("/proc/1/comm", "systemd")
        self.write("/etc/os-release", "ID=manjaro-arm")
        self.write("/proc/config.gz", gzip.compress(b"""# CONFIG_SCSI_UFSHCD is not set
# CONFIG_PHY_SAMSUNG_UFS is not set
# CONFIG_PCIE_GS201_CP is not set
CONFIG_CFG80211_REQUIRE_SIGNED_REGDB=y
CONFIG_CFG80211_USE_KERNEL_REGDB_KEYS=y
CONFIG_USB_CONFIGFS_NCM=y
"""))
        self.write("/proc/sys/kernel/modules_disabled", "0")
        self.write("/run/akita/transport", "akita usb0 169.254.42.1")
        self.directory("/run/akita/seat-started")
        self.directory("/run/systemd/system")
        self.directory("/sys/block/loop0")
        self.directory("/sys/bus/pci/devices")
        self.directory("/sys/class/net/lo")
        self.write("/sys/class/net/usb0/carrier", "1")
        self.write("/sys/class/net/usb0/operstate", "up")
        self.write("/sys/module/firmware_class/parameters/path")
        self.write("/etc/resolv.conf")
        self.write("/usr/share/applications/org.gnome.Settings.desktop")
        for name in wifi.MASKED:
            self.link(f"/etc/systemd/system/{name}.service", "/dev/null")
        names = [f"brcm/brcmfmac4383-pcie.google,zuma-akita.{s}" for s in ("bin", "txt", "clm_blob", "txcap_blob")]
        for name in names + list(wifi.REGDB):
            for prefix in ("", "/run/akita/lower"):
                self.write(prefix + wifi.FW + "/" + name, "synthetic")
        pins = patch.object(wifi, "REGDB", dict.fromkeys(wifi.REGDB, hashlib.sha256(b"synthetic").hexdigest()))
        pins.start()
        self.addCleanup(pins.stop)

    def add_station(self):
        dev = self.directory("/sys/devices/13120000.pcie/pci0000:00/0000:01:00.0")
        self.link("/sys/bus/pci/devices/0000:01:00.0", dev)
        for kind, value in (("vendor", "0x14e4"), ("device", "0x4449"), ("class", "0x028000")):
            (dev / kind).write_text(value)
        (dev / "driver").symlink_to(self.directory("/sys/bus/pci/drivers/brcmfmac"))
        nic = dev / "net" / wifi.WLAN
        nic.mkdir(parents=True)
        self.link("/sys/class/net/" + wifi.WLAN, nic)
        (nic / "device").symlink_to(dev)
        (nic / "flags").write_text("0x1002")
        phy = dev / "ieee80211/phy0"
        phy.mkdir(parents=True)
        (nic / "phy80211").symlink_to(phy)
        for prop, value in (("type", "wlan"), ("soft", "1"), ("hard", "0")):
            self.write("/sys/class/rfkill/rfkill7/" + prop, value)
        self.link("/sys/class/rfkill/rfkill7/device", phy)
        for module in wifi.MODULES:
            self.directory("/sys/module/" + module)
        self.write("/sys/module/rfkill/parameters/default_state", "0")

    def fake(self, *args, **kwargs):
        self.commands.append(args)
        if self.injection == args:
            raise wifi.Refused("injected failure")
        if args[0] == "findmnt":
            kind, options = {"/": ("overlay", "rw,upperdir=/run/akita/upper"), "/run": ("tmpfs", "rw"),
                             "/run/akita/lower": ("squashfs", "ro")}[args[-1]]
            return kind if args[3] == "FSTYPE" else options
        if args[0] == "id":
            return "1000"
        if args[0] == "passwd":
            return self.user
        if args[0] == "loginctl":
            return {"Name": "handset", "Active": "yes", "Display": "c1"}[args[-2]]
        if args[0] == "pacman":
            self.assertEqual(args[1:], ("-Q", "networkmanager", "wpa_supplicant"))
            return "networkmanager 1.46.0-2\nwpa_supplicant 2:2.10-8"
        if args[:2] == ("systemctl", "show"):
            if args[4] == "LoadState":
                return "not-found"
            return "active" if args[2] in self.active else "inactive"
        if args[:2] == ("systemctl", "list-units"):
            return ""
        if args[:4] == ("ip", "-4", "route", "get"):
            return "169.254.42.2 dev usb0 src 169.254.42.1"
        if args[:4] == ("ip", "-o", "-4", "addr"):
            return "2: usb0 inet 169.254.42.1/16 scope global usb0"
        if args == ("ip", "-o", "addr", "show", "dev", wifi.WLAN):
            return ""
        if args[-1] == "default":
            return self.route
        if args[0] == "nmcli":
            self.assertEqual(args[1], "-g")
            self.assertEqual(args[3:5], ("device", "show"))
            if args[-1] == "usb0":
                if args[2] == "GENERAL.STATE":
                    return "30 (disconnected)" if self.usb_managed else "10 (unmanaged)"
                self.assertEqual(args[2], "IP4.DNS,IP6.DNS")
                return self.usb_dns
            self.assertEqual(args[-1], wifi.WLAN)
            return "wifi" if args[2] == "GENERAL.TYPE" else "30 (disconnected)"
        self.modifications.append(args)
        if args == ("systemctl", "start", wifi.NM):
            self.active.add(wifi.WPA)
            self.session.unblock()
            if self.fail_start:
                raise wifi.Refused("start failed after unblocking")
            self.session.ready()
            self.active.add(wifi.NM)
        elif args == ("systemctl", "stop", wifi.NM, wifi.WPA):
            if self.fail_stop:
                raise wifi.Refused("stop failed")
            self.active.difference_update([wifi.NM, wifi.WPA])
        elif args == ("systemctl", "daemon-reload"):
            pass
        elif args[0] == "modprobe":
            if args[1] == "rfkill":
                self.assertEqual(args[2], "default_state=0")
                self.write("/sys/module/rfkill/parameters/default_state", "0")
            if args[1] == "brcmfmac":
                self.add_station()
        elif args[:2] in (("rfkill", "block"), ("rfkill", "unblock")):
            self.assertEqual(args[2], "7")
            self.write("/sys/class/rfkill/rfkill7/soft", "1" if args[1] == "block" else "0")
        elif args[0] == "ip" and wifi.WLAN in args:
            if "route" in args and "flush" in args:
                self.route = ""
        else:
            self.fail(f"Unexpected action {args}")
        return ""


class Gates(Fixture):
    def test_check_has_no_mutations(self):
        self.assertFalse(self.session.check())
        self.assertEqual(self.modifications, [])
        self.assertFalse(any(cmd[0] == "nmcli" for cmd in self.commands))

    def test_refuse_wrong_runtime_and_credentials(self):
        for file, value in (("/proc/device-tree/compatible", b"google,zuma-husky"),
                            ("/run/akita/transport", b"virt eth0 10.0.2.15"),
                            ("/sys/class/net/usb0/carrier", b"0"), ("/etc/resolv.conf", b"custom"),
                            ("/proc/config.gz", gzip.compress(b"CONFIG_SCSI_UFSHCD=y")),
                            (wifi.FW + "/regulatory.db", b"other"), (wifi.FW + "/regulatory.db.p7s", b"other"),
                            (wifi.FW + "/brcm/brcmfmac4383-pcie.google,zuma-akita.txt", b"changed")):
            with self.subTest(file=file):
                prior = self.session.path(file).read_bytes()
                self.write(file, value)
                with self.assertRaises(wifi.Refused):
                    self.session.enable()
                self.write(file, prior)
        self.user = "handset L"
        with self.assertRaises(wifi.Refused):
            self.session.enable()
        self.user = "handset P"
        self.active.remove("phosh.service")
        with self.assertRaises(wifi.Refused):
            self.session.enable()
        self.active.add("phosh.service")
        with patch.dict(os.environ, {"SSH_CONNECTION": "192.0.2.1 1800 169.254.42.1 2223"}):
            with self.assertRaises(wifi.Refused):
                self.session.enable()
        self.assertEqual(self.modifications, [])

    def test_reject_prior_state(self):
        for pathname in ("/sys/block/sda", "/sys/module/hci_uart", "/sys/module/pcie_gs201_cp",
                         "/etc/NetworkManager/system-connections/unrelated", "/sys/class/net/eth0"):
            with self.subTest(path=pathname):
                path = self.directory(pathname)
                with self.assertRaises(wifi.Refused):
                    self.session.enable()
                path.rmdir()
        self.route = "default via 169.254.42.2 dev usb0"
        with self.assertRaises(wifi.Refused):
            self.session.enable()
        self.assertEqual(self.modifications, [])

    def test_reject_ambiguous_or_unblocked_radio(self):
        self.add_station()
        radio = self.directory("/sys/class/rfkill/rfkill8")
        with self.assertRaises(wifi.Refused):
            self.session.enable()
        radio.rmdir()
        self.write("/sys/class/rfkill/rfkill7/soft", "0")
        with self.assertRaises(wifi.Refused):
            self.session.enable()
        self.assertEqual(self.modifications, [])


class Lifecycle(Fixture):
    def test_enable_and_stop(self):
        self.session.enable()
        self.assertEqual([cmd[1] for cmd in self.modifications if cmd[0] == "modprobe"],
                         ["rfkill", "phy_zuma_pcie", "pcie_gs201", "brcmfmac"])
        self.assertEqual(self.session.text("/sys/class/rfkill/rfkill7/soft"), "0")
        self.assertFalse(self.session.path(wifi.WORK + "/armed").exists())
        self.route = "default via 192.0.2.1 dev wlp1s0"
        self.write("/etc/resolv.conf", "# Generated by NetworkManager\nnameserver 192.0.2.1\n")
        self.session.verify()
        with self.assertRaises(wifi.Refused):
            self.session.enable()
        self.active.remove("phosh.service")
        self.session.stop()
        self.session.blocked()
        self.assertFalse(self.session.path(wifi.WORK).exists())
        self.assertEqual(self.session.text("/etc/resolv.conf"), "")
        self.assertFalse(any("usb0" in cmd or "unmask" in cmd for cmd in self.modifications))

    def test_already_blocked_station_does_not_reload(self):
        self.add_station()
        self.session.enable()
        self.assertFalse(any(cmd[0] == "modprobe" for cmd in self.modifications))
        self.session.stop()

    def test_unexpected_usb_management_rolls_back(self):
        self.usb_managed = True
        with self.assertRaises(wifi.Refused):
            self.session.enable()
        self.session.blocked()
        self.assertNotIn(wifi.NM, self.active)

    def test_usb_dns_rolls_back(self):
        self.usb_dns = "192.0.2.1"
        with self.assertRaises(wifi.Refused):
            self.session.enable()
        self.session.blocked()

    def test_cleanup_after_start_failure(self):
        self.fail_start = True
        with self.assertRaises(wifi.Refused):
            self.session.enable()
        self.session.blocked()
        self.assertIn(("rfkill", "block", "7"), self.modifications)
        self.assertFalse(self.session.path(wifi.WORK).exists())

    def test_reblock_even_if_unit_stop_fails(self):
        self.session.enable()
        self.fail_stop = True
        with self.assertRaises(wifi.Refused):
            self.session.stop()
        self.session.blocked()
        self.assertTrue(self.session.path(wifi.WORK).exists())

    def test_other_radio_after_enable_never_targeted(self):
        self.session.enable()
        self.write("/sys/class/rfkill/rfkill8/type", "bluetooth")
        self.write("/sys/class/rfkill/rfkill8/soft", "1")
        self.session.stop()
        self.assertEqual([cmd for cmd in self.modifications if cmd[0] == "rfkill"],
                         [("rfkill", "unblock", "7"), ("rfkill", "block", "7")])
        self.assertEqual(self.session.text("/sys/class/rfkill/rfkill8/soft"), "1")

    def test_unexpected_resolver_is_preserved_after_reblocking(self):
        self.session.enable()
        self.write("/etc/resolv.conf", "unrelated")
        with self.assertRaisesRegex(wifi.Refused, "resolver"):
            self.session.stop()
        self.session.blocked()
        self.assertEqual(self.session.text("/etc/resolv.conf"), "unrelated")

    def test_service_failure_path_and_one_shot_activation(self):
        self.session.enable()
        self.write("/proc/self/cgroup", "0::/system.slice/akita-mobile-wifi.service/.control")
        with patch.dict(os.environ, {"INVOCATION_ID": "a" * 32}):
            self.session.perform("retire")
            self.session.blocked()
            with self.assertRaises(FileNotFoundError):
                self.session.perform("unblock")
        self.assertEqual(self.modifications.count(("rfkill", "unblock", "7")), 1)

    def test_module_failure_never_starts_manager(self):
        self.injection = ("modprobe", "pcie_gs201")
        with self.assertRaises(wifi.Refused):
            self.session.enable()
        self.assertNotIn(("systemctl", "start", wifi.NM), self.commands)
        self.assertFalse(self.session.path(wifi.WORK).exists())

    def test_missing_masks_and_internal_entry_points_refused(self):
        self.session.path("/etc/systemd/system/NetworkManager.service").unlink()
        with self.assertRaises(wifi.Refused):
            self.session.enable()
        for mode in ("unblock", "retire", "verify"):
            with self.assertRaises(wifi.Refused):
                self.session.perform(mode)
        self.assertEqual(self.modifications, [])


class Configuration(unittest.TestCase):
    def test_signed_pair_matches_the_build_gate(self):
        self.assertEqual(wifi.REGDB, runpy.run_path(str(HERE / "stage_regdb.py"))["SHA256"])

    def test_private_profiles_no_auto_default_or_probes(self):
        self.assertIn("unmanaged-devices=interface-name:=usb0;*;except:interface-name:=wlp1s0\n", wifi.CONFIG)
        self.assertIn("no-auto-default=*", wifi.CONFIG)
        self.assertIn("[connectivity]\nenabled=false\nuri=\ninterval=0", wifi.CONFIG)
        self.assertIn("WWANEnabled=false", wifi.STATE)
        self.assertIn("TemporaryFileSystem=/etc/NetworkManager/system-connections:mode=0700", wifi.MANAGER)
        self.assertIn("/run/NetworkManager:mode=0755 /var/lib/NetworkManager:mode=0700", wifi.MANAGER)
        self.assertIn("--config-dir=/run/akita/mobile-wifi/empty", wifi.MANAGER)
        self.assertIn("ExecStopPost=", wifi.MANAGER)
        self.assertIn("libnm-device-plugin-bluetooth.so", wifi.MANAGER)
        self.assertIn("libnm-device-plugin-wwan.so", wifi.MANAGER)
        for text in (wifi.MANAGER, wifi.SUPPLICANT):
            self.assertNotIn("[Install]", text)
            self.assertNotIn("Restart=", text)


if __name__ == "__main__":
    unittest.main()
