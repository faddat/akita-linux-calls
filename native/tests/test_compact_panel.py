# SPDX-License-Identifier: GPL-2.0-only
"""Offline tests. No display, radio, root service or system bus is used."""

import configparser
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
import importlib.util
import io
import ipaddress
from pathlib import Path
import stat
import struct
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, Mock, call, patch
from xml.etree import ElementTree


WLAN = Path(__file__).resolve().parents[1] / "compact/wlan"
APP_ID = "org.manjaro.MobileWifi"
INSTALL = "/usr/local/lib/akita/compact/wlan/"
with patch.object(sys, "path", [str(WLAN)] + sys.path), patch.dict(sys.modules):
    sys.modules.pop("client", None)
    import client

AP = client.ROOT + "/AccessPoint/8"
ACTIVE = client.ROOT + "/ActiveConnection/42"
DEVICE = client.ROOT + "/Devices/1"
FIELDS = dict(Ssid=list(b"Example"), HwAddress="02:11:22:33:44:55", Mode=2,
              Flags=1, RsnFlags=0x188, LastSeen=92, Strength=80, Frequency=2437)
CHOICE = client.nearby(AP, FIELDS, 100)


def variant(signature, contents):
    return signature, contents


class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.meta = SimpleNamespace(st_mode=stat.S_IFSOCK | 0o660, st_uid=0, st_gid=1000)
        self.enterContext(patch.object(client, "handset", return_value=True))
        self.enterContext(patch.object(client.os, "lstat", return_value=self.meta))
        self.enterContext(patch.object(client.socket, "SO_PEERCRED", 17, create=True))
        self.socket = self.enterContext(patch.object(client.socket, "socket"))
        self.channel = self.socket.return_value.__enter__.return_value
        self.channel.getsockopt.return_value = struct.pack("3i", 1, 0, 0)

    def test_fixed_request_half_close_and_fragmented_response(self):
        for action, state in (("STATUS", "OFF"), ("ENABLE", "ON"),
                              ("STATUS", "CONNECTED"), ("STOP", "OFF")):
            self.channel.reset_mock()
            reply = (state + "\n").encode()
            self.channel.recv.side_effect = [reply[:1], reply[1:], b""]
            self.assertEqual(client.service(action), state)
            self.socket.assert_called_with(client.socket.AF_UNIX, client.socket.SOCK_STREAM)
            self.channel.connect.assert_called_once_with("/run/akita-wlan.sock")
            self.channel.sendall.assert_called_once_with((action + "\n").encode())
            self.channel.shutdown.assert_called_once_with(client.socket.SHUT_WR)
            calls = [item[0] for item in self.channel.method_calls]
            self.assertLess(calls.index("sendall"), calls.index("shutdown"))
            self.assertLess(calls.index("shutdown"), calls.index("recv"))
            for timeout_call in self.channel.settimeout.call_args_list:
                self.assertTrue(0 < timeout_call.args[0] <= client.TIMEOUTS[action])
        self.assertGreater(client.TIMEOUTS["ENABLE"], 120)

    def test_refuse_non_socket_wrong_mode_owner_peer_or_commands(self):
        for command in ("ENABLE\n", "JOIN", "SCAN", "STATUS\nSTOP", ""):
            with self.assertRaises(ValueError):
                client.service(command)
        for field, value in (("st_mode", stat.S_IFREG | 0o660), ("st_mode", stat.S_IFSOCK | 0o666),
                             ("st_mode", stat.S_IFLNK | 0o660), ("st_gid", 0), ("st_uid", 1000)):
            with patch.object(self.meta, field, value), self.assertRaises(ValueError):
                client.service("STATUS")
        self.socket.assert_not_called()
        self.channel.getsockopt.return_value = struct.pack("3i", 321, 1000, 1000)
        with self.assertRaises(ValueError):
            client.service("STATUS")
        self.channel.sendall.assert_not_called()

    def test_fail_closed_on_ambiguous_error_or_missing_eof(self):
        for reply in (b"", b"ON", b"ON\r\n", b"ERROR\n", b"ON\nOFF\n", b"CONNECTED\nx", b"\xff\n"):
            self.channel.recv.side_effect = [reply, b""]
            with self.assertRaises(ValueError):
                client.service("STATUS")
        self.channel.recv.side_effect = [b"ON\n", TimeoutError()]
        with self.assertRaises(TimeoutError):
            client.service("ENABLE")
        self.channel.recv.side_effect = [b"ON\n", b""]
        with self.assertRaises(ValueError):
            client.service("STOP")


class NetworkTests(unittest.TestCase):
    def setUp(self):
        self.manager = object.__new__(client.Manager)
        self.manager.device = DEVICE
        self.manager.V = variant
        self.manager.get = Mock(return_value=30)
        self.manager.access_point = Mock(return_value=CHOICE)
        self.manager.call = Mock(side_effect=[([AP],), ("/profile", ACTIVE, {})])

    def test_station_must_be_managed_wifi_and_bus_must_not_start_it(self):
        gio = MagicMock()
        bus = gio.bus_get_sync.return_value
        repository = SimpleNamespace(Gio=gio, GLib=SimpleNamespace(Variant=variant))
        with patch.dict(sys.modules, {"gi": Mock(), "gi.repository": repository}), \
                patch.object(client, "handset", return_value=True):
            for interface, kind, managed in (("wlp1s0", 2, False), ("usb0", 1, True), ("wlp1s0", 2, True)):
                device = dict(Interface=interface, DeviceType=kind, Managed=managed)
                bus.call_sync.return_value.unpack.side_effect = [(DEVICE,), (device,)]
                if managed and kind == 2:
                    self.assertEqual(client.Manager().device, DEVICE)
                else:
                    with self.assertRaises(ValueError):
                        client.Manager()
        first = bus.call_sync.call_args_list[0].args
        self.assertEqual(first[3:5], ("GetDeviceByIpIface", ("(s)", ("wlp1s0",))))
        for request in bus.call_sync.call_args_list:
            self.assertIs(request.args[6], gio.DBusCallFlags.NO_AUTO_START)
            self.assertGreater(request.args[7], 0)

    def test_only_named_recent_wpa2_personal_ccmp_networks(self):
        self.assertEqual(CHOICE.name, "Example")
        self.assertEqual(CHOICE.mac, FIELDS["HwAddress"])
        self.assertIsNotNone(client.nearby(AP, dict(FIELDS, RsnFlags=0x588), 100))  # transition
        for fields in (dict(Mode=1), dict(Flags=0), dict(RsnFlags=0), dict(RsnFlags=0x488),
                       dict(RsnFlags=0x288), dict(RsnFlags=0x388), dict(RsnFlags=0x144),
                       dict(LastSeen=0), dict(LastSeen=-1), dict(LastSeen=101), dict(Ssid=b""),
                       dict(Ssid=b"abc\x00"), dict(Ssid=b"\xff"), dict(Ssid=b"z" * 33),
                       dict(Ssid=b" leading"), dict(Ssid="a\u202eb".encode()),
                       dict(HwAddress="ff:ff:ff:ff:ff:ff"), dict(Frequency=6000), dict(Strength=101)):
            with self.subTest(fields=fields):
                self.assertIsNone(client.nearby(AP, dict(FIELDS, **fields), 100))
        self.assertIsNone(client.nearby("/other", FIELDS, 100))

    def test_deduplication_repeated_names_and_vanished_access_points(self):
        distinct = replace(CHOICE, path=AP + "1", strength=95, bssid=bytes.fromhex("021122334466"))
        self.manager.call.side_effect = [([AP, AP + "1", AP + "2", AP + "3"],)]
        self.manager.access_point.side_effect = [CHOICE, distinct, CHOICE, ValueError()]
        self.assertEqual(self.manager.networks(False), (distinct, CHOICE))
        self.manager.call.assert_called_once_with(DEVICE, client.WIRELESS, "GetAllAccessPoints")

    def test_scan_only_on_request_and_wait_for_updated_scan(self):
        self.manager.get.side_effect = [20, 20, 21]
        self.manager.call.side_effect = [(), ([AP],)]
        with patch.object(client.time, "sleep") as pause:
            self.assertEqual(self.manager.networks(True), (CHOICE,))
        pause.assert_called_once()
        self.assertEqual(self.manager.call.call_args_list[0],
                         call(DEVICE, client.WIRELESS, "RequestScan", ("(a{sv})", ({},))))

    def test_password_rules_and_volatile_user_profile(self):
        for invalid in (None, "", "abc1234", "a" * 65, "z" * 64, "abcdé123", "abcdefgh\n"):
            self.assertFalse(client.valid_password(invalid))
        for valid in ("abcd 123", "!" * 63, "a0" * 32):
            self.assertTrue(client.valid_password(valid))
        self.assertEqual(self.manager.activate(CHOICE, "sample 123"), ACTIVE)
        request = self.manager.call.call_args
        self.assertEqual(request.args[:3], (client.ROOT, client.NM, "AddAndActivateConnection2"))
        signature, (settings, device, ap, options) = request.args[3]
        self.assertEqual((signature, device, ap), ("(a{sa{sv}}ooa{sv})", DEVICE, AP))
        self.assertEqual(options, {"persist": ("s", "volatile")})
        profile = settings["connection"]
        self.assertEqual(profile["permissions"], ("as", ["user:handset:"]))
        self.assertEqual(profile["interface-name"], ("s", "wlp1s0"))
        self.assertEqual(profile["autoconnect"], ("b", False))
        self.assertNotIn(CHOICE.name, profile["id"][1])
        self.assertEqual(settings["802-11-wireless"]["ssid"], ("ay", list(CHOICE.ssid)))
        self.assertEqual(settings["802-11-wireless"]["bssid"], ("ay", list(CHOICE.bssid)))
        security = settings["802-11-wireless-security"]
        self.assertEqual(security["key-mgmt"], ("s", "wpa-psk"))
        self.assertEqual(security["proto"], ("as", ["rsn"]))
        self.assertEqual(security["psk"], ("s", "sample 123"))
        self.assertEqual(settings["ipv4"]["method"], ("s", "auto"))
        self.assertEqual(settings["ipv4"]["ignore-auto-dns"], ("b", False))
        self.assertEqual(settings["ipv6"]["method"], ("s", "disabled"))

    def test_stale_choices_and_changed_device_state_cannot_submit_credentials(self):
        for modified in (None, replace(CHOICE, ssid=b"New"), replace(CHOICE, bssid=b"123456")):
            self.manager.call.reset_mock()
            self.manager.call.side_effect = [([AP],)]
            self.manager.access_point.return_value = modified
            with self.assertRaises(ValueError):
                self.manager.activate(CHOICE, "sample 123")
            self.manager.call.assert_called_once_with(DEVICE, client.WIRELESS, "GetAllAccessPoints")
        self.manager.get.return_value = 100
        self.manager.call.reset_mock()
        with self.assertRaises(ValueError):
            self.manager.activate(CHOICE, "sample 123")
        self.manager.call.assert_not_called()

    def test_waits_for_specific_active_connection_and_confirms_ipv4(self):
        self.manager.get.side_effect = [1, 2, ACTIVE + "1", 2, ACTIVE, 100, "/config",
                                        [{"address": "127.0.0.1"}, {"address": "10.1.0.2"}]]
        with patch.object(client.time, "sleep") as pause:
            self.assertEqual(self.manager.wait_connected(ACTIVE), "10.1.0.2")
        self.assertEqual(pause.call_count, 2)
        self.manager.call.side_effect = [()]
        with patch.object(client.time, "monotonic", side_effect=[10, 66]), self.assertRaises(TimeoutError):
            self.manager.wait_connected(ACTIVE)
        self.manager.call.assert_called_once_with(client.ROOT, client.NM, "DeactivateConnection",
                                                  ("(o)", (ACTIVE,)))

    def test_direct_chat_ranges_match_mobile_chat(self):
        # The Rust core's localhost exception is for loopback tests only.
        # Compare public Wi-Fi guidance with the normal Linux address picker.
        spec = importlib.util.spec_from_file_location(
            "test_wifi_chat", WLAN.parents[2] / "iroh/chat/linux/chat.py")
        chat = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {spec.name: chat}):
            spec.loader.exec_module(chat)
        eligible = ("10.0.0.2", "10.255.255.254", "172.16.0.1", "172.31.255.254",
                    "192.168.1.2", "169.254.1.0", "169.254.42.1", "169.254.254.255")
        excluded = ("127.0.0.1", "0.0.0.0", "224.1.1.1", "8.8.8.8", "100.64.0.1",
                    "100.127.255.254", "172.15.255.254", "172.32.0.1", "192.0.2.10",
                    "192.169.0.1", "169.254.0.255", "169.254.255.0", "169.254.255.23")
        for address in eligible + excluded:
            with self.subTest(address=address):
                expected = address in eligible
                self.assertEqual(chat.eligible(ipaddress.IPv4Address(address)), expected)
                self.assertEqual(client.supports_direct_chat(address), expected)
        for value in ("", "invalid", "fd00::1"):
            self.assertFalse(client.supports_direct_chat(value))

    def test_chat_incompatible_lease_still_completes_join(self):
        self.manager.get.side_effect = [2, ACTIVE, 100, "/config", [{"address": "100.64.8.2"}]]
        self.assertEqual(self.manager.wait_connected(ACTIVE), "100.64.8.2")
        self.manager.call.assert_not_called()


class Application:
    def __init__(self, application_id):
        self.application_id = application_id

    def quit(self):
        self.do_shutdown()

    def do_shutdown(self):
        pass


class PanelTests(unittest.TestCase):
    def setUp(self):
        self.labels, self.buttons = [], {}
        gtk = self.gtk = MagicMock()
        gtk.Application = Application
        gtk.Button.side_effect = self.button
        gtk.Label.side_effect = self.label
        gtk.InputHints = SimpleNamespace(NO_SPELLCHECK=1, PRIVATE=2)
        gtk.Entry.side_effect = self.entry
        self.glib = MagicMock()
        repository = SimpleNamespace(Gtk=gtk, Gdk=MagicMock(), GLib=self.glib, Pango=MagicMock())
        spec = importlib.util.spec_from_file_location("test_wifi_ui", WLAN / "panel.py")
        ui = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {"gi": Mock(), "gi.repository": repository, "client": client}), \
                patch.object(sys, "path", sys.path[:]):
            spec.loader.exec_module(ui)
        self.service = self.enterContext(patch.object(client, "service"))
        self.manager_constructor = self.enterContext(patch.object(client, "Manager"))
        self.manager = self.manager_constructor.return_value
        self.thread = self.enterContext(patch.object(ui.threading, "Thread"))
        self.panel = ui.Panel()

    def label(self, label, **kwargs):
        self.labels.append(label)
        return MagicMock()

    def button(self, label=None):
        widget = MagicMock()
        widget.connect.side_effect = lambda signal, handler: setattr(widget, signal, lambda: handler(widget))
        self.buttons[label] = widget
        return widget

    @staticmethod
    def entry():
        widget = MagicMock(text="")
        widget.connect.side_effect = lambda signal, handler: setattr(widget, signal, lambda: handler(widget))
        widget.get_text.side_effect = lambda: widget.text

        def change(value):
            widget.text = value
            widget.changed()

        widget.set_text.side_effect = change
        return widget

    def complete(self, action):
        self.assertEqual(self.panel.pending, action)
        self.thread.return_value.start.assert_called()
        self.assertTrue(self.thread.call_args.kwargs["daemon"])
        self.glib.idle_add.reset_mock()
        self.thread.call_args.kwargs["target"]()
        self.glib.idle_add.assert_called_once()
        callback, *args = self.glib.idle_add.call_args.args
        self.assertFalse(callback(*args))

    def password_form(self):
        self.service.return_value = "ON"
        self.manager.networks.return_value = (CHOICE,)
        self.panel.do_activate()
        self.complete("STATUS")
        self.assertIn(CHOICE.name, self.labels)
        self.assertTrue(any(CHOICE.mac in label for label in self.labels))
        self.buttons[None].clicked()
        self.manager.activate.assert_not_called()
        return self.panel.entry

    def test_desktop_and_explicit_work_off_main_thread(self):
        desktop = configparser.ConfigParser()
        desktop.read(WLAN / (APP_ID + ".desktop"))
        app = desktop["Desktop Entry"]
        self.assertEqual(self.panel.application_id, APP_ID)
        self.assertEqual(app["Exec"], "/usr/bin/python3 -IB " + INSTALL + "panel.py")
        self.assertEqual(app["Icon"], INSTALL + APP_ID + ".svg")
        self.assertTrue(ElementTree.parse(WLAN / Path(app["Icon"]).name).getroot().tag.endswith("svg"))
        self.service.return_value = "OFF"
        self.panel.do_activate()
        self.panel.do_activate()
        self.thread.assert_called_once()
        self.service.assert_not_called()
        self.complete("STATUS")
        self.manager_constructor.assert_not_called()
        self.service.assert_called_once_with("STATUS")
        self.assertIn("Wi-Fi is off", self.labels)
        self.assertTrue(any("30 minutes" in text for text in self.labels))
        self.service.return_value = "ON"
        self.manager.networks.return_value = ()
        self.buttons["Turn on Wi-Fi"].clicked()
        self.buttons["Turn on Wi-Fi"].clicked()
        self.assertEqual(self.thread.call_count, 2)
        self.complete("ENABLE")
        self.manager.networks.assert_called_once_with(False)
        self.assertIn("No recent networks", self.labels)
        self.buttons["Scan"].clicked()
        self.complete("SCAN")
        self.manager.networks.assert_called_with(True)
        self.service.return_value = "OFF"
        self.buttons["Turn off Wi-Fi"].clicked()
        self.complete("STOP")
        self.assertEqual(self.service.call_args_list,
                         [call("STATUS"), call("ENABLE"), call("STATUS"), call("STOP")])
        self.manager.activate.assert_not_called()

    def test_password_is_private_and_discarded_on_cancel_or_close(self):
        entry = self.password_form()
        entry.set_visibility.assert_called_once_with(False)
        entry.set_input_purpose.assert_called_once_with(self.gtk.InputPurpose.PASSWORD)
        entry.set_input_hints.assert_called_once_with(3)
        entry.set_text("short")
        self.buttons["Join"].set_sensitive.assert_called_with(False)
        self.buttons["Join"].clicked()
        self.assertIsNone(self.panel.pending)
        entry.set_text("sample 123")
        self.buttons["Join"].set_sensitive.assert_called_with(True)
        old_join = self.buttons["Join"]
        self.buttons["Cancel"].clicked()
        self.assertEqual(entry.text, "")
        self.buttons[None].clicked()
        entry = self.panel.entry
        entry.set_text("sample 123")
        old_join.clicked()
        self.assertIsNone(self.panel.pending)
        self.buttons["×"].clicked()
        self.assertEqual(entry.text, "")
        self.assertTrue(self.panel.closed)
        self.manager.activate.assert_not_called()
        self.service.assert_called_once_with("STATUS")

    def test_join_needs_explicit_tap_and_status_confirmation_even_after_list_expires(self):
        entry = self.password_form()
        entry.set_text("sample 123")
        self.panel.expire(self.panel.generation)
        self.assertFalse(self.panel.view.networks)
        self.assertIs(self.panel.entry, entry)
        self.manager.activate.assert_not_called()
        self.service.side_effect = ["ON", "CONNECTED"]
        self.manager.activate.return_value = ACTIVE
        self.manager.wait_connected.return_value = "10.0.1.2"
        self.buttons["Join"].clicked()
        self.assertEqual(entry.text, "")
        self.assertIsNone(self.panel.entry)
        self.manager.activate.assert_not_called()
        self.complete("JOIN")
        self.service.assert_has_calls([call("STATUS")] * 3)
        self.manager.activate.assert_called_once_with(CHOICE, "sample 123")
        self.manager.wait_connected.assert_called_once_with(ACTIVE)
        self.assertIn("10.0.1.2", self.labels)
        self.assertIn("Mobile Chat", self.labels)
        self.assertTrue(any("Refresh" in text for text in self.labels))
        self.assertNotIn("sample 123", " ".join(self.labels))
        self.assertFalse(self.panel.view.networks)

    def test_pairing_advice_tracks_current_address_without_disconnecting(self):
        self.service.return_value = "CONNECTED"
        self.manager.address.side_effect = ["100.64.8.2", "", "169.254.8.2"]
        self.panel.do_activate()
        self.complete("STATUS")
        self.assertIn("Connected", self.labels)
        self.assertIn("100.64.8.2", self.labels)
        self.assertIn("Local network can’t use this address", " ".join(self.labels))
        self.assertNotIn("Select", " ".join(self.labels))
        self.assertIn("Turn off Wi-Fi", self.buttons)
        self.labels.clear()
        self.buttons["Refresh address"].clicked()
        self.complete("STATUS")
        self.assertIn("IPv4 address unavailable", self.labels)
        self.assertNotIn("Select", " ".join(self.labels))
        self.labels.clear()
        self.buttons["Refresh address"].clicked()
        self.complete("STATUS")
        self.assertIn("169.254.8.2", self.labels)
        self.assertIn("Select this Wi-Fi address", " ".join(self.labels))
        self.assertEqual(self.service.call_args_list, [call("STATUS")] * 3)
        self.manager.activate.assert_not_called()

    def test_no_stale_choices_failure_disclosure_or_late_callbacks_after_close(self):
        output = io.StringIO()
        with redirect_stderr(output), redirect_stdout(output):
            entry = self.password_form()
            entry.set_text("sample 123")
            self.manager.activate.side_effect = ValueError("sample 123 on Example")
            self.labels.clear()
            self.buttons["Join"].clicked()
            self.complete("JOIN")
            self.assertFalse(self.panel.view.networks)
            self.assertTrue(any("Couldn’t join" in text for text in self.labels))
            self.assertNotIn("sample 123", " ".join(self.labels))
            self.assertNotIn("Example", " ".join(self.labels))
            self.buttons["Scan"].clicked()
            self.buttons["×"].clicked()
            self.complete("SCAN")
            self.assertFalse(self.panel.view.networks)
            self.assertNotIn("Example", " ".join(self.labels))
        self.assertEqual(output.getvalue(), "")

    def test_failed_stop_requires_a_fresh_explicit_retry(self):
        self.service.side_effect = ["ON", TimeoutError("private details"), ValueError(), "OFF"]
        self.manager.networks.return_value = ()
        self.panel.do_activate()
        self.complete("STATUS")
        self.buttons["Turn off Wi-Fi"].clicked()
        self.complete("STOP")
        self.assertEqual(self.panel.view.state, "ERROR")
        self.assertIn("Wi-Fi may still be on", " ".join(self.labels))
        self.assertNotIn("private details", " ".join(self.labels))
        self.assertNotIn("Wi-Fi is off", self.labels)
        self.assertNotIn("Turn on Wi-Fi", self.buttons)
        stale = self.buttons["Retry stop"]
        self.buttons["Check again"].clicked()
        self.complete("STATUS")
        self.assertEqual(self.panel.view.state, "ERROR")
        self.assertEqual(self.service.call_args_list, [call("STATUS"), call("STOP"), call("STATUS")])
        stale.clicked()
        self.assertIsNone(self.panel.pending)
        retry = self.buttons["Retry stop"]
        retry.clicked()
        retry.clicked()
        self.assertEqual(self.thread.call_count, 4)
        self.complete("STOP")
        self.assertEqual(self.service.call_args_list,
                         [call("STATUS"), call("STOP"), call("STATUS"), call("STOP")])
        self.assertIn("Wi-Fi is off", self.labels)
        self.assertEqual(self.panel.view.state, "OFF")
        self.manager_constructor.assert_called_once_with()
        self.manager.activate.assert_not_called()

    def test_service_error_on_join_clears_password_and_skips_bus(self):
        self.service.side_effect = TimeoutError("private details")
        secret = ["sample 123"]
        view = client.perform("JOIN", CHOICE, secret)
        self.assertEqual(view, client.View("ERROR", problem="service"))
        self.assertEqual(secret, [])
        self.manager_constructor.assert_not_called()
        self.panel.do_activate()
        self.complete("STATUS")
        self.assertIn("Wi-Fi status unknown", self.labels)
        self.assertNotIn("private details", " ".join(self.labels))
        self.assertNotIn("Turn on Wi-Fi", self.buttons)
        stale = self.buttons["Retry stop"]
        self.service.side_effect = None
        self.service.return_value = "ON"
        self.manager_constructor.side_effect = RuntimeError()
        self.buttons["Check again"].clicked()
        self.complete("STATUS")
        self.assertIn("Turn off Wi-Fi", self.buttons)
        self.assertIn("Scan", self.buttons)
        stale.clicked()
        self.assertIsNone(self.panel.pending)
        self.service.assert_called_with("STATUS")


if __name__ == "__main__":
    unittest.main()
