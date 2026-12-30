# SPDX-License-Identifier: GPL-2.0-only
"""Mock macOS host tools and sockets. Exercise the real mac_ncm verifier offline."""

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import socket
import subprocess
import unittest
from unittest.mock import MagicMock, Mock, call, patch


SPEC = spec_from_file_location("desk_mac", Path(__file__).resolve().parents[1] / "compact/desk/mac.py")
mac = module_from_spec(SPEC)
SPEC.loader.exec_module(mac)

SOURCE = "169.254.73.30"
PEER = ("169.254.42.1", 24829)
CONFIG = """en0: flags=8863<UP,RUNNING> mtu 1500
    inet 192.0.2.3 netmask 0xffffff00
    status: active
en9: flags=8863<UP,BROADCAST,RUNNING,MULTICAST> mtu 1500
    inet 169.254.73.30 netmask 0xffff0000 broadcast 169.254.255.255
    status: active
"""
REGISTRY = """+-o Gadget  <class IOUSBHostDevice, registered>
  | "USB Product Name" = "akita RAM lab"
  | "idVendor" = 7531
  | "idProduct" = 260
  +-o Data  <class AppleUSBNCMData, registered>
    +-o en9  <class IOEthernetInterface, registered>
      | "BSD Name" = "en9"
"""
ROUTES = "default 192.0.2.1 UGSc en0\n169.254 link#12 UCSI en9 !\n"
IFCONFIG = ("/sbin/ifconfig", "-a")
IOREG = ("/usr/sbin/ioreg", "-r", "-c", "IOUSBHostDevice", "-l", "-w", "0")
NETSTAT = ("/usr/sbin/netstat", "-rn")


class DeskMac(unittest.TestCase):
    def patched(self, obj, attr, *args, **kwargs):
        change = patch.object(obj, attr, *args, **kwargs)
        self.addCleanup(change.stop)
        return change.start()

    def setUp(self):
        self.patched(mac.sys, "platform", "darwin")
        self.now = 0
        self.clock = self.patched(mac, "time")
        self.clock.monotonic.side_effect = lambda: self.now
        self.clock.sleep.side_effect = self.sleep
        self.tables = {IFCONFIG: CONFIG, IOREG: REGISTRY, NETSTAT: ROUTES}
        self.output = self.patched(subprocess, "check_output", side_effect=self.inspect)
        self.index = self.patched(socket, "if_nametoindex", return_value=12)
        self.create = self.patched(socket, "socket", side_effect=self.new_socket)
        self.udp = MagicMock()
        self.udp.__enter__.return_value = self.udp
        self.udp.getsockname.return_value = (SOURCE, 39212)
        self.tcp = self.stream()

    @staticmethod
    def stream():
        conn = Mock()
        conn.getsockopt.return_value = 12
        conn.getsockname.return_value = (SOURCE, 9312)
        conn.getpeername.return_value = PEER
        return conn

    def sleep(self, seconds):
        self.assertLessEqual(seconds, 0.5)
        self.now += seconds

    def inspect(self, args, **options):
        self.assertIn(args, (IFCONFIG, IOREG, NETSTAT))
        self.assertEqual(options["stdin"], subprocess.DEVNULL)
        self.assertEqual(options["stderr"], subprocess.DEVNULL)
        self.assertTrue(0 < options["timeout"] <= 2)
        return self.tables[args]

    def new_socket(self, family, kind):
        self.assertEqual(family, socket.AF_INET)
        if kind == socket.SOCK_DGRAM:
            return self.udp
        self.assertEqual(kind, socket.SOCK_STREAM)
        return self.tcp

    def refuse(self, interface=None):
        with self.assertRaises(TimeoutError) as error:
            mac.connect(interface, timeout=0.125)
        self.assertEqual(self.now, 0.125)
        self.assertEqual(str(error.exception), "No verified Pixel 8a USB receiver became ready in time")
        self.now = 0

    def test_auto_pins_before_connect_and_rechecks_before_return(self):
        self.assertIs(mac.connect(None), self.tcp)
        self.assertEqual(self.output.call_args_list[0].args, (IFCONFIG,))
        self.assertEqual([c.args[0] for c in self.output.call_args_list], [IFCONFIG, IOREG, NETSTAT] * 2)
        self.assertEqual(self.tcp.method_calls, [
            call.setsockopt(socket.IPPROTO_IP, 25, 12), call.bind((SOURCE, 0)),
            call.getsockopt(socket.IPPROTO_IP, 25), call.getsockname(),
            call.settimeout(1), call.connect(PEER), call.getpeername(),
            call.getsockopt(socket.IPPROTO_IP, 25), call.getsockname(), call.settimeout(None),
        ])
        self.assertEqual(self.udp.connect.call_count, 2)
        self.udp.send.assert_not_called()
        self.udp.sendto.assert_not_called()
        self.clock.sleep.assert_not_called()

    def test_invalid_inputs_fail_before_discovery(self):
        for bad in ("", "auto", "en9\n", "eth0", "en 9", "en-9", "en９", "en" + "9" * 14, 9):
            with self.subTest(interface=bad), self.assertRaises(ValueError):
                mac.connect(bad)
        for bad in (True, None, "60", 0, -1, float("nan"), float("inf"), 10**500):
            with self.subTest(timeout=bad), self.assertRaises(ValueError):
                mac.connect(None, timeout=bad)
        with patch.object(mac.sys, "platform", "linux"), self.assertRaises(ValueError):
            mac.connect("en9")
        self.output.assert_not_called()
        self.create.assert_not_called()

    def test_no_fallback_or_ambiguous_source(self):
        self.refuse("en8")
        for bad in ("", CONFIG.replace("en9", "bridge0"), CONFIG + "en9: flags=0\n",
                    CONFIG.replace("192.0.2.3", "169.254.1.1"), CONFIG.replace("active", "inactive"),
                    CONFIG.replace("RUNNING", "DOWN"), CONFIG.replace("0xffff0000", "0xffffff00"),
                    CONFIG + "    inet 192.0.2.7 netmask 0xff000000\n"):
            self.tables[IFCONFIG] = bad
            self.refuse()
        for bad in ("169.254.42.1", "169.254.43.1", "169.254.44.1", "169.254.0.1",
                    "169.254.255.1", "169.254.1.999", "192.0.2.8"):
            self.tables[IFCONFIG] = CONFIG.replace(SOURCE, bad)
            self.refuse()
        self.create.assert_not_called()

    def test_reject_wrong_gadget_competing_route_and_bad_probe(self):
        for bad in (REGISTRY * 2, REGISTRY.replace("akita", "husky"),
                    REGISTRY.replace("AppleUSBNCMData", "Other"), REGISTRY.replace("en9", "en7")):
            self.tables[IOREG] = bad
            self.refuse()
        self.tables[IOREG] = REGISTRY
        for bad in (ROUTES.replace("link#12", "link#8"), ROUTES.replace("en0", "en9"),
                    ROUTES + "169.254 link#7 UCSI en8\n"):
            self.tables[NETSTAT] = bad
            self.refuse()
        self.create.assert_not_called()
        self.tables[NETSTAT] = ROUTES
        self.udp.getsockname.return_value = ("192.0.2.1", 1000)
        self.refuse()
        self.tcp.connect.assert_not_called()

    def test_preconnect_binding_errors_close_without_dialing(self):
        for error in ("setsockopt", "bind", "getsockopt", "getsockname"):
            self.tcp = self.stream()
            getattr(self.tcp, error).side_effect = OSError("sensitive system detail")
            self.refuse()
            self.tcp.connect.assert_not_called()
            self.tcp.close.assert_called_once_with()
        self.tcp = self.stream()
        self.tcp.getsockopt.return_value = 0
        self.refuse()
        self.tcp.connect.assert_not_called()
        self.tcp.close.assert_called_once_with()

    def test_recheck_rejects_link_and_endpoint_changes(self):
        changes = [
            lambda: self.tables.update({IOREG: REGISTRY.replace("akita", "komodo")}),
            lambda: self.tables.update({IFCONFIG: CONFIG.replace("active", "inactive")}),
            lambda: self.tables.update({NETSTAT: ""}),
            lambda: setattr(self.tcp.getpeername, "return_value", (PEER[0], 80)),
            lambda: setattr(self.tcp.getsockname, "return_value", ("192.0.2.1", 9911)),
            lambda: setattr(self.tcp.getsockopt, "return_value", 1),
            self.replace_source, self.replace_index,
        ]
        for change in changes:
            self.tables = {IFCONFIG: CONFIG, IOREG: REGISTRY, NETSTAT: ROUTES}
            self.index.return_value = 12
            self.udp.getsockname.return_value = (SOURCE, 39212)
            self.tcp = self.stream()
            self.tcp.connect.side_effect = lambda peer: change()
            self.refuse()
            self.tcp.connect.assert_called_once_with(PEER)
            self.tcp.close.assert_called_once_with()

    def replace_source(self):
        self.tables[IFCONFIG] = CONFIG.replace(SOURCE, "169.254.73.31")
        self.udp.getsockname.return_value = ("169.254.73.31", 39212)

    def replace_index(self):
        self.index.return_value = 4
        self.tables[NETSTAT] = ROUTES.replace("link#12", "link#4")

    def test_retry_until_link_and_receiver_are_ready(self):
        first = self.tcp
        self.tables[IFCONFIG] = ""

        def refused(peer):
            self.tcp = self.stream()
            raise ConnectionRefusedError("private")

        def advance(seconds):
            self.sleep(seconds)
            self.tables[IFCONFIG] = CONFIG

        self.clock.sleep.side_effect = advance
        first.connect.side_effect = refused
        connected = mac.connect("en9", timeout=1.25)
        self.assertIs(connected, self.tcp)
        first.close.assert_called_once_with()
        self.assertEqual(self.now, 1)
        self.tcp.settimeout.assert_has_calls([call(0.25), call(None)])
        self.tcp.close.assert_not_called()

    def test_shared_deadline_and_redaction(self):
        def slow(args, **options):
            self.assertLessEqual(options["timeout"], 0.25)
            self.now += options["timeout"]
            raise subprocess.TimeoutExpired("private", options["timeout"], output="private")

        self.output.side_effect = slow
        self.refuse()
        self.create.assert_not_called()
        self.output.side_effect = self.inspect
        self.tcp.connect.side_effect = lambda peer: self.sleep(0.125)
        self.refuse()
        self.tcp.close.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
