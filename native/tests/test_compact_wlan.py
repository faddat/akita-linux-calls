# SPDX-License-Identifier: GPL-2.0-only
"""Synthetic embedded Akita only. No commands, real sockets or network operations."""
import gzip
from importlib.util import module_from_spec, spec_from_file_location
import os
from pathlib import Path
import shutil
import socket
import struct
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[2]
WLAN = ROOT / "native/compact/wlan"


def load(name, path):
    spec = spec_from_file_location(name, path)
    obj = module_from_spec(spec)
    spec.loader.exec_module(obj)
    return obj


# Reuse the existing fake PCI tree, signed-database pins, module actions and
# command firewall. Only the test fixture module gets a new mobile reference.
base = load("wlan_fixture", ROOT / "wifi/test_mobile_wifi.py")
with tempfile.TemporaryDirectory() as stage:
    shutil.copyfile(WLAN / "control.py", Path(stage) / "control.py")
    shutil.copyfile(ROOT / "wifi/mobile/akita_wifi.py", Path(stage) / "akita_wifi.py")
    ctrl = load("wlan_control", Path(stage) / "control.py")
base.wifi = wifi = ctrl.mobile


class Peer:
    family, type = socket.AF_UNIX, socket.SOCK_STREAM

    def __init__(self, data, credentials, *, broken=False):
        self.data, self.credentials, self.broken = data, credentials, broken
        self.response = []

    def getsockname(self):
        return ctrl.SOCKET

    def getsockopt(self, level, key, size):
        assert (level, key, size) == (socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
        return struct.pack("iII", *self.credentials)

    def settimeout(self, value):
        assert 0 <= value <= 2

    def recv(self, size):
        assert 1 <= size <= 8
        part, self.data = self.data[:1], self.data[1:]
        return part

    def sendall(self, response):
        if self.broken:
            raise BrokenPipeError()
        self.response.append(response)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass


class Embedded(base.Fixture):
    def setUp(self):
        super().setUp()
        self.session = ctrl.Compact(self.session.root, self.fake)
        self.active.remove("akita-access.service")
        self.session.path("/run/akita/transport").unlink()
        self.session.path("/usr/share/applications/org.gnome.Settings.desktop").unlink()
        self.write("/sys/class/net/usb0/carrier", "0")
        self.write("/run/akita/boot-source", "embedded\n")
        self.write("/run/akita/model", "akita\n")
        ready = self.directory("/run/akita/seat-ready")
        ready.chmod(0o700)
        mode = self.write("/etc/akita-compact-mode", "akita\n")
        mode.chmod(0o444)
        self.write("/proc/self/mounts", """tmpfs /run tmpfs rw,nosuid,nodev 0 0
/dev/loop0 /run/akita/lower squashfs ro,nodev 0 0
overlay / overlay rw,lowerdir=/run/akita/lower,upperdir=/run/akita/upper,workdir=/run/akita/work 0 0
""")
        self.write(wifi.PLUGIN + "/libnm-device-plugin-wifi.so", "fixture")
        firmware = self.session.path(wifi.FW)
        digest = wifi.REGDB["regulatory.db"]
        names = sorted(str(p.relative_to(firmware)) for p in firmware.rglob("*") if p.is_file())
        self.assertEqual(len(names), 6)
        for prefix in ("", "/run/akita/lower"):
            self.write(prefix + wifi.FW + "/MANIFEST.sha256", "".join(f"{digest}  {p}\n" for p in names))
        self.locked, self.connection = "no", "30"
        self.usb = "2: usb0 inet 169.254.42.1/16 scope global usb0"
        self.original_stat = Path.stat

        def fixture_stat(path, *args, **kwargs):
            st = self.original_stat(path, *args, **kwargs)
            return os.stat_result((*st[:4], 0, 0, *st[6:])) if path in (mode, ready) else st

        for p in (patch.object(Path, "stat", fixture_stat),
                  patch.object(socket, "SO_PEERCRED", 17, create=True),
                  patch.object(socket, "socket", side_effect=AssertionError("No real socket")),
                  patch.object(ctrl.signal, "signal"), patch.object(ctrl.os, "umask"),
                  patch.dict(os.environ, {}, clear=True)):
            p.start()
            self.addCleanup(p.stop)

    def fake(self, *args, **kwargs):
        self.assertNotEqual(args[0], "pacman")
        if args[0] == "loginctl" and args[-2] == "LockedHint":
            return self.locked
        if args == ("ip", "-o", "addr", "show", "dev", "usb0"):
            self.commands.append(args)
            return self.usb
        if args == ("nmcli", "-g", "GENERAL.STATE", "device", "show", wifi.WLAN):
            self.commands.append(args)
            return self.connection + " (fixture)"
        if args == ("systemctl", "start", ctrl.NM):
            self.modifications.append(args)
            self.active.add(ctrl.WPA)
            self.directory(ctrl.WORK)
            self.session.prepare()
            if self.fail_start:
                raise wifi.Refused("Startup after unblock")
            self.session.ready()
            self.active.add(ctrl.NM)
            return ""
        if args == ("systemctl", "stop", ctrl.NM, ctrl.WPA):
            self.modifications.append(args)
            if self.fail_stop:
                raise wifi.Refused("Stop timeout")
            self.active.difference_update((ctrl.NM, ctrl.WPA))
            self.connection = "30"
            self.session.retire()
            work = self.session.path(ctrl.WORK)
            if work.exists():
                shutil.rmtree(work)
            return ""
        return super().fake(*args, **kwargs)

    def send(self, data, expected, credentials=(42, 1000, 1000)):
        peer = Peer(data, credentials, broken=expected is None)
        with (patch.object(ctrl.sys, "argv", ["control.py"]), patch.object(socket, "socket", return_value=peer),
              patch.object(ctrl, "Compact", return_value=self.session)):
            self.assertEqual(ctrl.main(), 1 if expected is None else 0)
        self.assertEqual(peer.response, [] if expected is None else [expected])

    def test_off_and_protocol_do_not_touch_radio_or_activate_dbus(self):
        self.send(b"STATUS\n", b"OFF\n")
        for bad in (b"", b"ENABLE", b"ENABLE\n\n", b"ENABLE\nSTATUS\n", b"enable\n", b"STOP\r\n",
                    b"STATUS\nx", b"ENABLE \n", b"\xff", b"\0ENABLE\n"):
            with self.subTest(data=bad):
                self.send(bad, b"ERROR\n")
        for peer in ((1, 1000, 1000), (42, 0, 0), (42, 999, 1000), (42, 1000, 999)):
            self.send(b"ENABLE\n", b"ERROR\n", peer)
        self.assertFalse(self.modifications)
        self.assertFalse(any(args[0] == "nmcli" for args in self.commands))

    def test_fail_closed_before_loading(self):
        for name, data in (("/run/akita/model", b"virt\n"), ("/run/akita/boot-source", b"usb\n"),
                           ("/proc/device-tree/compatible", b"google,zuma-husky\0"),
                           ("/proc/cmdline", b"akita.lab=virt"), ("/proc/self/mounts", b"other / ext4 rw 0 0"),
                           ("/proc/config.gz", gzip.compress(b"CONFIG_SCSI_UFSHCD=y")),
                           (wifi.FW + "/MANIFEST.sha256", b"changed"),
                           (wifi.FW + "/regulatory.db.p7s", b"changed"),
                           ("/run/akita/lower" + wifi.FW + "/regulatory.db", b"changed"),
                           ("/etc/resolv.conf", b"custom")):
            with self.subTest(path=name):
                original = self.session.path(name).read_bytes()
                self.write(name, data)
                self.send(b"ENABLE\n", b"ERROR\n")
                self.write(name, original)
        for path in ("/sys/block/sda", "/sys/module/btbcm", "/sys/class/net/eth0", "/sys/module/pcie_gs201_cp"):
            with self.subTest(path=path):
                self.directory(path)
                self.send(b"ENABLE\n", b"ERROR\n")
                self.session.path(path).rmdir()
        for path in (wifi.PLUGIN + "/libnm-device-plugin-wwan.so", wifi.PROFILES[0] + "/profile"):
            self.write(path, "fixture")
            self.send(b"ENABLE\n", b"ERROR\n")
            self.session.path(path).unlink()
        self.route = "default dev usb0"
        self.send(b"ENABLE\n", b"ERROR\n")
        self.route = ""
        self.usb = ""
        self.send(b"ENABLE\n", b"ERROR\n")
        self.assertFalse(self.modifications)

    def test_claimed_active_seat_required(self):
        self.locked = "yes"
        self.send(b"ENABLE\n", b"ERROR\n")
        self.locked = "no"
        self.user = "handset L"
        self.send(b"ENABLE\n", b"ERROR\n")
        self.user = "handset P"
        self.active.remove("phosh.service")
        self.send(b"ENABLE\n", b"ERROR\n")
        self.active.add("phosh.service")
        self.session.path("/run/akita/seat-ready").rmdir()
        self.send(b"ENABLE\n", b"ERROR\n")
        self.assertFalse(self.modifications)

    def test_full_lifecycle_with_unplugged_usb(self):
        self.send(b"ENABLE\n", b"ON\n")
        self.assertEqual(self.modifications[:4], [("modprobe", "rfkill", "default_state=0"),
                         ("modprobe", "phy_zuma_pcie"), ("modprobe", "pcie_gs201"), ("modprobe", "brcmfmac")])
        self.assertIn(("rfkill", "unblock", "7"), self.modifications)
        self.assertFalse(self.session.path(ctrl.ARMED).exists())
        self.assertEqual(self.session.text(ctrl.WORK + "/NetworkManager.conf"), wifi.CONFIG.strip())
        self.assertEqual(self.session.text(ctrl.WORK + "/NetworkManager.state"), wifi.STATE.strip())
        self.route, self.connection = "default dev wlp1s0", "100"
        self.write("/etc/resolv.conf", "# Generated by NetworkManager\nnameserver 192.0.2.1\n")
        self.send(b"STATUS\n", b"CONNECTED\n")
        self.send(b"ENABLE\n", b"CONNECTED\n")
        self.assertEqual(self.modifications.count(("rfkill", "unblock", "7")), 1)
        self.send(b"STOP\n", b"OFF\n")
        self.assertIn(("rfkill", "block", "7"), self.modifications)
        self.session.blocked()
        self.assertFalse(self.route)
        self.assertFalse(self.session.text("/etc/resolv.conf"))
        self.send(b"ENABLE\n", b"ON\n")
        self.send(b"STOP\n", b"OFF\n")
        self.assertFalse(any("usb0" in args for args in self.modifications))

    def test_no_usb_and_timeout_hook_without_phosh(self):
        shutil.rmtree(self.session.path("/sys/class/net/usb0"))
        self.send(b"ENABLE\n", b"ON\n")
        self.assertFalse(any("usb0" in args for args in self.commands))
        self.active.remove("phosh.service")
        self.write("/proc/self/cgroup", "0::/system.slice/akita-wlan-manager.service/.control\n")
        with patch.dict(os.environ, {"INVOCATION_ID": "a" * 32}):
            self.session.hook("--retire")
        self.session.blocked()
        self.assertFalse(self.session.path(ctrl.OWNED).exists())

    def test_never_target_unrelated_radio(self):
        self.add_station()
        self.write("/sys/class/rfkill/rfkill8/type", "bluetooth")
        self.send(b"ENABLE\n", b"ERROR\n")
        self.assertFalse(self.modifications)
        shutil.rmtree(self.session.path("/sys/class/rfkill/rfkill8"))
        self.send(b"ENABLE\n", b"ON\n")
        self.write("/sys/class/rfkill/rfkill8/type", "bluetooth")
        self.send(b"STOP\n", b"ERROR\n")
        self.session.blocked(cleanup=True)
        self.assertFalse(any("8" in cmd for cmd in self.modifications))

    def test_failed_start_or_usb_policy_cleans_up(self):
        self.fail_start = True
        self.send(b"ENABLE\n", b"ERROR\n")
        self.session.blocked()
        self.fail_start, self.usb_managed = False, True
        self.send(b"ENABLE\n", b"ERROR\n")
        self.session.blocked()
        self.usb_managed, self.usb_dns = False, "unexpected"
        self.send(b"ENABLE\n", b"ERROR\n")
        self.session.blocked()
        self.assertFalse(any("usb0" in args for args in self.modifications))
        for item in (ctrl.OWNED, ctrl.ARMED, ctrl.WORK):
            self.assertFalse(self.session.path(item).exists())

    def test_service_stop_failure_retries_radio_cleanup(self):
        self.send(b"ENABLE\n", b"ON\n")
        self.fail_stop = True
        self.send(b"STOP\n", b"ERROR\n")
        self.session.blocked()
        self.assertTrue(self.session.path(ctrl.OWNED).is_file())
        self.fail_stop = False
        self.send(b"STOP\n", b"OFF\n")
        self.assertFalse(self.session.path(ctrl.OWNED).exists())

    def test_failed_acknowledgement_stops_activation(self):
        self.send(b"ENABLE\n", None)
        self.session.blocked()

    def test_changed_usb_policy_ends_session(self):
        self.send(b"ENABLE\n", b"ON\n")
        self.usb_managed = True
        self.send(b"STATUS\n", b"ERROR\n")
        self.session.blocked()
        self.assertFalse(any("usb0" in args for args in self.modifications))
        self.assertNotIn(ctrl.NM, self.active)

    def test_failed_partial_probe_blocks_known_device(self):
        def failed_probe():
            self.add_station()
            self.write("/sys/class/rfkill/rfkill7/soft", "0")
            raise wifi.Refused("injected late load failure")
        with patch.object(self.session, "load", failed_probe):
            self.send(b"ENABLE\n", b"ERROR\n")
        self.assertNotIn(("rfkill", "unblock", "7"), self.modifications)
        self.assertNotIn(("systemctl", "start", ctrl.NM), self.modifications)
        self.session.blocked()

    def test_concurrent_request_and_wrong_endpoint_are_inert(self):
        with patch.object(ctrl.fcntl, "flock", side_effect=BlockingIOError):
            self.send(b"ENABLE\n", b"ERROR\n")
        with patch.object(Peer, "getsockname", return_value="/run/other.sock"):
            self.send(b"ENABLE\n", b"ERROR\n")
        with patch.object(Peer, "recv", side_effect=TimeoutError):
            self.send(b"ENABLE\n", b"ERROR\n")
        self.assertFalse(self.modifications)

    def test_no_independent_service_unblock(self):
        self.add_station()
        with self.assertRaises(wifi.Refused):
            self.session.hook("--prepare")
        with self.assertRaises(FileNotFoundError):
            self.session.prepare()
        self.assertFalse(self.modifications)


class Units(unittest.TestCase):
    def test_only_socket_enabled_and_bounded_lifetime(self):
        text = (WLAN / "akita-wlan.socket").read_text()
        for setting in ("Accept=yes", "ListenStream=" + ctrl.SOCKET, "SocketUser=root", "SocketGroup=handset",
                        "SocketMode=0660", "WantedBy=sockets.target"):
            self.assertIn(setting, text.splitlines())
        for path in WLAN.glob("*.service"):
            data = path.read_text()
            self.assertNotIn("[Install]", data)
            self.assertIn("Restart=no", data)
        manager = (WLAN / ctrl.NM).read_text()
        for item in ("ConditionPathExists=" + ctrl.ARMED, "BindsTo=" + ctrl.WPA + " phosh.service",
                     "RuntimeMaxSec=30min", "ExecStartPre=", "--prepare", "--verify", "ExecStopPost=", "--retire",
                     "TemporaryFileSystem=/run/NetworkManager:", "/var/lib/NetworkManager:mode=0700",
                     "/etc/NetworkManager/system-connections:mode=0700", "--config-dir=/run/akita-wlan/empty"):
            self.assertIn(item, manager)
        self.assertIn("unmanaged-devices=interface-name:=usb0;*;except:interface-name:=wlp1s0", wifi.CONFIG)
        self.assertIn("[connectivity]\nenabled=false\nuri=\ninterval=0", wifi.CONFIG)
        self.assertIn("WWANEnabled=false", wifi.STATE)


if __name__ == "__main__":
    unittest.main()
