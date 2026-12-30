# SPDX-License-Identifier: GPL-2.0-only
"""Guest gate and activation checks with synthetic files and simulated D-Bus calls."""
from contextlib import ExitStack
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


SIM = Path(__file__).resolve().parents[1] / "compact/wlan/sim"


def load(name):
    spec = spec_from_file_location("wlab_" + name, SIM / "guest" / (name + ".py"))
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


lab = load("lab")
seat = load("seat")


class VirtualLab(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.compat = self.root / "proc/device-tree/compatible"
        self.flags = self.root / "proc/cmdline"
        self.driver = self.root / "sys/devices/virtual/mac80211_hwsim"
        self.driver.mkdir(parents=True)
        self.phys = self.root / "sys/class/ieee80211"
        self.phys.mkdir(parents=True)
        (self.root / "sys/module/mac80211_hwsim").mkdir(parents=True)
        for name in ("phy0", "phy1"):
            (self.driver / name).mkdir()
            (self.phys / name).symlink_to(self.driver / name)
        for path, content in (
                (self.compat, b"linux,dummy-virt\0"),
                (self.root / "etc/akita-compact-mode", b"akita\n"),
                (self.root / "proc/1/comm", b"systemd\n"),
                (self.flags, b"wlab.virtual=1 systemd.unit=wlab.target net.ifnames=0\n")):
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_bytes(content)
        self.net = list(enumerate(["lo", "hwsim0", "wlan0", "wlp1s0"]))
        stack.enter_context(patch.object(lab, "socket", SimpleNamespace(if_nameindex=lambda: self.net)))
        stack.enter_context(patch.object(lab, "os", SimpleNamespace(getuid=lambda: 0, geteuid=lambda: 0)))
        self.cmd = stack.enter_context(patch.object(lab, "run", side_effect=[b"1.46.0-2", b""]))

    def test_only_virtual_board(self):
        lab.check_board(self.root)
        self.assertEqual(self.cmd.call_count, 2)
        self.cmd.reset_mock()
        self.compat.write_bytes(b"google,zuma-akita\0google,zuma\0")
        with self.assertRaises(ValueError):
            lab.check_board(self.root)
        self.cmd.assert_not_called()

    def test_no_external_network(self):
        self.net.append((42, "eth0"))
        with self.assertRaises(ValueError):
            lab.check_board(self.root)
        self.net.pop()
        self.cmd.side_effect = [b"1.46.0-2", b"default via 192.0.2.1"]
        with self.assertRaises(ValueError):
            lab.check_board(self.root)

    def test_require_radio_provenance_before_start(self):
        (self.phys / "phy1").unlink()
        (self.phys / "phy1").mkdir()
        with self.assertRaises(ValueError):
            lab.check_board(self.root)
        self.cmd.assert_not_called()

    def test_duplicated_selector_and_missing_flag(self):
        original = self.flags.read_bytes()
        for data in (b"", original + b"wlab.virtual=1", original.replace(b"wlab.target", b"multi-user.target")):
            self.flags.write_bytes(data)
            with self.assertRaises(ValueError):
                lab.check_board(self.root)
        self.cmd.assert_not_called()

    def test_secret_is_exclusive_and_removed(self):
        path = self.root / "test"
        with ExitStack() as stack:
            lab.private_text(stack, path, "temporary")
            self.assertEqual(path.stat().st_mode & 0o777, 0o400)
            with self.assertRaises(FileExistsError):
                lab.private_text(stack, path, "replacement")
            self.assertEqual(path.read_text(), "temporary")
        self.assertFalse(path.exists())


class Station(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.key = stack.enter_context(patch.object(seat, "KEY"))
        self.key.read_text.return_value = "fixture"
        self.status = stack.enter_context(patch.object(seat, "status"))
        self.query = stack.enter_context(patch.object(seat, "query", return_value=b""))
        self.resolve = stack.enter_context(patch.object(
            seat, "socket", SimpleNamespace(gethostbyname=Mock(return_value="10.77.8.1"))))
        stack.enter_context(patch.object(seat, "time", SimpleNamespace(sleep=Mock())))
        self.m = Mock()
        self.m.networks.return_value = [SimpleNamespace(ssid=b"MobileLab")]
        self.m.activate.return_value = "/active"
        self.m.wait_connected.return_value = "10.77.8.20"
        self.m.get.side_effect = ["/connection", 0x05]
        self.m.call.side_effect = [(), (["/connection"],), ([],)]
        self.m.address.return_value = ""
        self.client = SimpleNamespace(Manager=lambda: self.m, ACTIVE="active", NM="nm", ROOT="/nm")
        self.exchange = Mock()

    def test_disconnect_waits_for_profile_removal(self):
        seat.exercise_station(self.client, self.exchange)
        self.exchange.assert_called_once_with("10.77.8.20", self.status)
        self.assertEqual(self.m.call.call_count, 3)
        self.assertEqual(self.m.call.call_args_list[0].args[2], "DeactivateConnection")
        self.status.assert_called_with("RETIRED")

    def test_wrong_or_multiple_networks_never_get_key(self):
        wrong = SimpleNamespace(ssid=b"Another")
        for options in ([], [wrong], [wrong, self.m.networks.return_value[0]]):
            self.m.networks.return_value = options
            with self.assertRaises(ValueError):
                seat.exercise_station(self.client, self.exchange)
        self.m.activate.assert_not_called()
        self.key.read_text.assert_not_called()

    def test_no_chat_with_unexpected_route_lease_or_dns(self):
        for lease, route, answer in (("10.77.8.1", b"", "10.77.8.1"),
                                     ("10.77.8.20", b"default", "10.77.8.1"),
                                     ("10.77.8.20", b"", "192.0.2.1")):
            self.m.wait_connected.return_value = lease
            self.query.return_value = route
            self.resolve.gethostbyname.return_value = answer
            with self.assertRaises(ValueError):
                seat.exercise_station(self.client, self.exchange)
        self.exchange.assert_not_called()

    def test_no_chat_on_persistent_profile(self):
        self.m.get.side_effect = ["/connection", 1]
        with self.assertRaises(ValueError):
            seat.exercise_station(self.client, self.exchange)
        self.exchange.assert_not_called()

    def test_profile_must_disappear(self):
        self.m.call.side_effect = [()] + [(["/connection"],)] * 24
        with self.assertRaises(TimeoutError):
            seat.exercise_station(self.client, self.exchange)
        self.assertNotIn("RETIRED", [c.args[0] for c in self.status.call_args_list])
