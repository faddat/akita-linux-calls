# SPDX-License-Identifier: GPL-2.0-only
"""Offline LAN launcher tests. Every kernel, GTK and headset dependency is fake."""

from contextlib import redirect_stderr
import importlib.util
import io
from ipaddress import IPv4Address
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch

CLIENT = Path(__file__).resolve().parents[1] / "client"
sys.path.insert(0, str(CLIENT))
import lan  # noqa: E402
from session import Session  # noqa: E402

ID = "0123456789abcdef" * 4
CLI = ["--binary", "/bin/akita-iroh", "--key", "/private/local-key", "--peer-id", ID.upper(),
       "--bind", "10.77.0.1", "--peer-addr", "10.77.0.2", "--card", "2"]


class Terminal(io.StringIO):
    def isatty(self):
        return True


def load_ui():
    spec = importlib.util.spec_from_file_location("lan_ui_fixture", CLIENT / "app.py")
    module = importlib.util.module_from_spec(spec)
    repo = SimpleNamespace(Gtk=SimpleNamespace(Application=object), Gdk=Mock(), GLib=Mock())
    with patch.dict(sys.modules, {"gi": Mock(), "gi.repository": repo, "voice": Mock()}):
        spec.loader.exec_module(module)
    return module


class LANTests(unittest.TestCase):
    def setUp(self):
        self.args = lan.arguments(CLI)
        self.addr = {"family": "inet", "local": "10.77.0.1", "prefixlen": 24, "broadcast": "10.77.0.255"}
        self.link = {"ifindex": 3, "ifname": "eth1", "flags": ["UP", "BROADCAST"], "addr_info": [self.addr]}
        self.links = [self.link]
        self.route = {"dst": "10.77.0.2", "from": "10.77.0.1", "dev": "eth1"}

        def local_ip(command, **_kwargs):
            self.assertEqual(command[:3], ["ip", "-j", "-4"])
            if command[3:] == ["address", "show"]:
                data = self.links
            else:
                self.assertEqual(command[3:], ["route", "get", str(self.args.peer_addr), "from", str(self.args.bind)])
                data = [self.route]
            return SimpleNamespace(stdout=json.dumps(data).encode())

        self.ip = Mock(side_effect=local_ip)
        self.dialer = Mock()
        self.dialer.return_value.run.return_value = 0
        self.headset = Mock()
        self.output = Terminal()
        modules = {"headset": SimpleNamespace(headset_factory=self.headset),
                   "app": SimpleNamespace(Dialer=self.dialer)}
        for mock in (patch("lan.subprocess.run", self.ip), patch.dict(sys.modules, modules),
                     patch.object(sys, "stdin", Terminal("START\n")), patch.object(sys, "stdout", self.output)):
            mock.start()
            self.addCleanup(mock.stop)

    def test_all_options_required_and_no_live_bypass(self):
        with redirect_stderr(io.StringIO()):
            for i in range(0, len(CLI), 2):
                with self.subTest(option=CLI[i]), self.assertRaises(SystemExit):
                    lan.arguments(CLI[:i] + CLI[i + 2:])
            for extra in (["--yes"], ["--lab-peer", "1"], ["--relay-url", "https://invalid"], ["--loopback"]):
                with self.subTest(extra=extra), self.assertRaises(SystemExit):
                    lan.arguments(CLI + extra)
        self.ip.assert_not_called()

    def test_private_ipv4_only(self):
        for ip in ("0.0.0.0", "127.0.0.1", "169.254.1.2", "100.64.1.2", "8.8.8.8", "192.0.2.1",
                   "172.32.0.1", "224.0.0.1", "255.255.255.255", "::1", "10.77.0.2:7777", "host.local"):
            for option in ("--bind", "--peer-addr"):
                with self.subTest(option=option, ip=ip), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                    lan.arguments(CLI + [option, ip])
        for ip in ("10.0.0.1", "172.16.0.1", "172.31.1.1", "192.168.1.2"):
            self.assertEqual(lan.private_address(ip), IPv4Address(ip))
        self.ip.assert_not_called()

    def test_bad_id_card_and_self_call(self):
        for option, value in (("--peer-id", ID[:-1]), ("--peer-id", "x" * 64), ("--card", "-1"),
                              ("--card", "32"), ("--card", "default"), ("--peer-addr", "10.77.0.1")):
            with self.subTest(value=value), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                lan.arguments(CLI + [option, value])

    def assertBlocked(self):
        with self.assertRaises(OSError):
            lan.launch(self.args)
        self.headset.assert_not_called()
        self.dialer.assert_not_called()

    def test_network_broadcast_and_off_subnet(self):
        self.addr["prefixlen"] = 26
        for last in (0, 63, 64, 255):
            with self.subTest(last=last):
                self.args.peer_addr = IPv4Address(f"10.77.0.{last}")
                self.assertBlocked()
        self.args.peer_addr = IPv4Address("10.77.0.2")
        self.addr["broadcast"] = "10.77.0.2"
        self.assertBlocked()
        self.addr["broadcast"] = "10.77.0.63"
        for last in (0, 63):
            self.addr["local"] = f"10.77.0.{last}"
            self.args.bind = IPv4Address(self.addr["local"])
            self.assertBlocked()

    def test_no_ambiguous_local_or_unusable_interface(self):
        for flags in ([], ["UP", "LOOPBACK"], ["UP", "POINTOPOINT"], ["UP", "NO-CARRIER"]):
            self.link["flags"] = flags
            self.assertBlocked()
        self.link["flags"] = ["UP"]
        self.links.append(self.link)
        self.assertBlocked()
        self.links.pop()
        self.links.append({"addr_info": [{"family": "inet", "local": "10.77.0.2"}]})
        self.assertBlocked()
        self.links.clear()
        self.assertBlocked()

    def test_direct_unicast_route_required(self):
        for patch_values in ({"dev": "eth0"}, {"gateway": "10.77.0.254"}, {"type": "broadcast"},
                             {"type": "local"}, {"type": "blackhole"}, {"dst": "default"}, {"via": {}}):
            with self.subTest(route=patch_values), patch.dict(self.route, patch_values):
                self.assertBlocked()
        self.ip.side_effect = FileNotFoundError()
        self.assertBlocked()

    def test_prompt_is_interactive_and_explicit(self):
        for response in (Terminal("yes\n"), Terminal("STARTED\n"), Terminal(""), Terminal("\n")):
            with patch.object(sys, "stdin", response):
                self.assertEqual(lan.launch(self.args), 1)
        with patch.object(sys, "stdin", io.StringIO("START\n")), self.assertRaises(ValueError):
            lan.launch(self.args)
        self.headset.assert_not_called()
        self.dialer.assert_not_called()

    def test_pin_headset_and_display_whole_id(self):
        self.assertEqual(lan.launch(self.args), 0)
        self.headset.assert_called_once_with(2)
        self.headset.return_value.assert_not_called()  # preflight did not create a voice worker
        args, kwargs = self.dialer.call_args
        self.assertEqual(args, ("lan", ["/bin/akita-iroh", "run", "--key", "/private/local-key", "--peer-id", ID,
                                       "--bind", "10.77.0.1:7777", "--peer-addr", "10.77.0.2:7777"]))
        profile = kwargs["lan"]
        self.assertEqual("".join(profile.display_id.split()), ID)
        self.assertIn(profile.display_id, self.output.getvalue())
        self.assertIn("USB headset card 2", self.output.getvalue())
        self.assertIn("No emergency service", self.output.getvalue())
        self.assertNotIn("/private/local-key", self.output.getvalue())
        self.link["ifindex"] += 1
        with self.assertRaises(OSError):
            profile.verify()

    def test_usb_preflight_failure_never_starts_listener(self):
        self.headset.side_effect = ValueError("USB headset unavailable")
        with self.assertRaises(ValueError):
            lan.launch(self.args)
        self.dialer.assert_not_called()

    def test_injected_worker_preserves_consent_gate_and_journal_label(self):
        factory = Mock()
        self.assertEqual(lan.launch(self.args, voice_factory=factory, journal_peer=2), 0)
        self.headset.assert_not_called()
        self.assertEqual(self.dialer.call_args.args[0], 2)
        profile = self.dialer.call_args.kwargs["lan"]
        ui = object.__new__(load_ui().Dialer)
        ui.lan, ui.transport = profile, Mock()
        s = Session(ui.send, self.dialer.call_args.kwargs["voice_factory"], Mock(), Mock())
        s.event({"type": "ready"})
        s.call()
        s.event({"type": "connected", "incoming": False})
        factory.assert_not_called()
        s.event({"type": "control", "data": "answer"})
        factory.return_value.start.assert_called_once_with()
        s.hangup()
        factory.return_value.stop.assert_called_once_with()
        s.event({"type": "disconnected"})
        s.event({"type": "connected", "incoming": True})
        s.event({"type": "control", "data": "call"})
        s.event({"type": "control", "data": "answer"})
        self.assertEqual(s.state, "incoming")
        self.assertEqual(factory.call_count, 1)
        s.answer()
        self.assertEqual(factory.call_count, 2)
        ui.transport.send.assert_has_calls([call("control", "answer")])

    def test_lan_and_virtual_windows_have_distinct_labels(self):
        lan.launch(self.args)
        profile = self.dialer.call_args.kwargs["lan"]

        class Application:
            def __init__(self, **options):
                self.options = options
                self.quit = Mock()

        spec = importlib.util.spec_from_file_location("lan_window_fixture", CLIENT / "app.py")
        module = importlib.util.module_from_spec(spec)
        gtk = Mock(Application=Application)
        repo = SimpleNamespace(Gtk=gtk, Gdk=Mock(), GLib=Mock(), Gio=Mock())
        with patch.dict(sys.modules, {"gi": Mock(), "gi.repository": repo, "voice": Mock()}):
            spec.loader.exec_module(module)
            for mode in (profile, None):
                gtk.Label.reset_mock()
                d = module.Dialer(1, ["helper"], voice_factory=Mock(), lan=mode)
                d.start_listener = Mock()
                d.do_activate()
                labels = [item.kwargs["label"] for item in gtk.Label.call_args_list]
                if mode:
                    self.assertEqual(d.options["flags"], repo.Gio.ApplicationFlags.NON_UNIQUE)
                    self.assertIn(profile.display_id, labels)
                    self.assertIn("Private LAN  ·  USB headset", labels)
                    self.assertIn("No emergency service", labels)
                    self.assertFalse(any("virtual" in text or "LAB" in text for text in labels))
                else:
                    self.assertIn("Bob", labels)
                    self.assertIn("Isolated network  ·  virtual audio", labels)
                    self.assertNotIn(profile.display_id, labels)

    def test_interface_change_between_invitation_and_answer(self):
        lan.launch(self.args)
        ui = object.__new__(load_ui().Dialer)
        ui.lan, ui.transport = self.dialer.call_args.kwargs["lan"], Mock()
        s = Session(ui.send, self.dialer.call_args.kwargs["voice_factory"], Mock(), Mock())
        s.event({"type": "ready"})
        s.event({"type": "connected", "incoming": True})
        s.event({"type": "control", "data": "call"})
        self.route["gateway"] = "10.77.0.200"
        s.answer()
        ui.transport.send.assert_not_called()
        self.headset.return_value.assert_not_called()
        self.assertEqual(s.state, "error")

    def test_route_lost_while_caller_waits_for_answer(self):
        lan.launch(self.args)
        ui = object.__new__(load_ui().Dialer)
        ui.lan, ui.transport = self.dialer.call_args.kwargs["lan"], Mock()
        s = Session(ui.send, self.dialer.call_args.kwargs["voice_factory"], Mock(), Mock())
        s.event({"type": "ready"})
        s.call()
        s.event({"type": "connected", "incoming": False})
        self.route["dev"] = "other"
        s.event({"type": "control", "data": "answer"})
        self.headset.return_value.assert_not_called()
        self.assertEqual(s.state, "ending")
        ui.transport.send.assert_any_call("control", "hangup")


if __name__ == "__main__":
    unittest.main()
