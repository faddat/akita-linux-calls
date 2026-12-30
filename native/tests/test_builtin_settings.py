# SPDX-License-Identifier: GPL-2.0-only
"""Exercise the compact Settings app with synthetic files and in-memory preferences."""

from io import StringIO
from pathlib import Path
import runpy
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch


APP = Path(__file__).resolve().parents[1] / "compact/apps/settings.py"
app = runpy.run_path(str(APP))
NA = "Unavailable"


class Tree:
    """A read-only synthetic path. No operation touches the host filesystem."""

    def __init__(self, files, key=""):
        self.files = files
        self.key = key

    def __truediv__(self, part):
        return Tree(self.files, f"{self.key}/{part}")

    def open(self, mode, encoding):
        assert (mode, encoding) == ("r", "ascii")
        if self.key not in self.files:
            raise FileNotFoundError(self.key)
        value = self.files[self.key]
        if isinstance(value, Exception):
            raise value
        return StringIO(value)

    def iterdir(self):
        prefix = self.key + "/"
        names = {key[len(prefix) :].split("/")[0] for key in self.files if key.startswith(prefix)}
        if not names:
            raise FileNotFoundError(self.key)
        return (self / name for name in names)


class SessionTests(unittest.TestCase):
    def test_preview(self):
        preview = app["preview"]
        for hour, expected in [(0, "12:01 AM"), (12, "12:01 PM"), (23, "11:01 PM")]:
            stamp = SimpleNamespace(tm_hour=hour, tm_min=1, tm_sec=9)
            self.assertEqual(preview(stamp, False, False), expected)
            self.assertEqual(preview(stamp, True, True), f"{hour:02d}:01:09")
            self.assertEqual(preview(stamp, False, True), expected.replace(" ", ":09 "))

    def test_session_fields_are_whitelisted(self):
        files = {
            "/sys/class/power_supply/unit-private/type": "Battery\n",
            "/sys/class/power_supply/unit-private/present": "1\n",
            "/sys/class/power_supply/unit-private/scope": "System\n",
            "/sys/class/power_supply/unit-private/status": "Discharging\n",
            "/sys/class/power_supply/unit-private/capacity": "67\n",
            "/sys/class/power_supply/other/type": "Battery\n",
            "/sys/class/power_supply/other/scope": "Device\n",
            "/sys/class/power_supply/usb/type": "USB\n",
            "/proc/uptime": "90301.80 987654.00\n",
            "/proc/meminfo": "MemTotal:  8388608 kB\nMemFree: 64 kB\nMemAvailable:\t3670016 kB\n",
            "/proc/sys/kernel/osrelease": "7.3.0-rc2-private-123456\n",
        }
        self.assertEqual(
            app["details"](Tree(files)),
            {
                "Battery": "67% · Discharging",
                "Uptime": "1d 1h 5m",
                "Available RAM": "3.5 of 8.0 GiB",
                "Kernel": "Linux 7.3.0-rc2",
            },
        )

    def test_missing_and_invalid_fields_are_redacted(self):
        for files in (
            {},
            {
                "/proc/uptime": PermissionError("private"),
                "/proc/meminfo": "MemTotal: 1 kB\nMemAvailable: 2 kB",
                "/proc/sys/kernel/osrelease": "named-machine-6.4.2",
            },
            {
                "/proc/uptime": "9" * 9000,
                "/proc/meminfo": "MemTotal: 1 kB\nmissing",
                "/proc/sys/kernel/osrelease": UnicodeError("private"),
            },
        ):
            self.assertEqual(set(app["details"](Tree(files)).values()), {NA})

    def test_uptime_boundaries(self):
        for value, label in [
            ("0.01 0", "Under a minute"),
            ("60 0", "1m"),
            ("3600 0", "1h 0m"),
            ("-3", NA),
            ("6.0private", NA),
            ("inf", NA),
        ]:
            self.assertEqual(app["uptime"](value), label)

    def test_charge_limits_unknown_status_and_ambiguous_supplies(self):
        battery = app["battery"]
        files = {"/one/type": "Battery", "/one/status": "private"}
        for capacity, label in [
            ("0", "0%"),
            ("100", "100%"),
            ("101", NA),
            ("-2", NA),
            ("42%", NA),
        ]:
            files["/one/capacity"] = capacity
            self.assertEqual(battery(Tree(files)), label)
        files.update({"/one/capacity": "25", "/two/type": "Battery"})
        self.assertEqual(battery(Tree(files)), NA)
        files["/two/present"] = "0"
        self.assertEqual(battery(Tree(files)), "25%")


class Variant:
    def __init__(self, kind, value):
        self.kind = kind
        self.value = value

    def get_type_string(self):
        return self.kind

    def unpack(self):
        return self.value


class PreferenceTests(unittest.TestCase):
    def setUp(self):
        self.gio = Mock()
        self.schema = self.gio.SettingsSchemaSource.get_default.return_value.lookup.return_value
        self.schema.get_path.return_value = "/org/gnome/desktop/interface/"
        self.schema.get_key.return_value.range_check.return_value = True
        self.values = {
            "clock-format": Variant("s", "24h"),
            "clock-show-seconds": Variant("b", False),
            "show-battery-percentage": Variant("b", False),
            "enable-animations": Variant("b", True),
            "unrelated": Variant("b", True),
        }
        self.schema.has_key.side_effect = self.values.__contains__
        self.store = self.gio.Settings.new_full.return_value
        self.store.is_writable.return_value = True
        self.store.get_value.side_effect = self.values.__getitem__

        def write(key, value):
            self.values[key] = value
            return True

        self.store.set_value.side_effect = write

    def prefs(self):
        return app["Preferences"](self.gio, Variant)

    def test_only_supported_desktop_keys_round_trip(self):
        prefs = self.prefs()
        self.gio.SettingsSchemaSource.get_default.return_value.lookup.assert_called_once_with(
            "org.gnome.desktop.interface", True
        )
        self.assertEqual(set(prefs.targets), set(self.values) - {"unrelated"})
        self.store.set_value.assert_not_called()
        for key in prefs.targets:
            current, writable = prefs.state(key)
            self.assertTrue(writable)
            self.assertTrue(prefs.change(key, not current))
            self.assertEqual(prefs.state(key), (not current, True))
        self.assertEqual(self.values["clock-format"].value, "12h")
        self.assertTrue(prefs.change("clock-format", True))
        self.assertEqual(self.values["clock-format"].value, "24h")

    def test_no_schema_or_unexpected_schema_path_never_opens_settings(self):
        self.schema.get_path.return_value = None
        self.assertFalse(self.prefs().targets)
        self.gio.SettingsSchemaSource.get_default.return_value.lookup.return_value = None
        self.assertFalse(self.prefs().targets)
        self.gio.SettingsSchemaSource.get_default.return_value = None
        self.assertFalse(self.prefs().targets)
        self.gio.Settings.new_full.assert_not_called()

    def test_absent_wrong_type_and_range_restricted_keys_omitted(self):
        self.values.pop("clock-show-seconds")
        self.values["enable-animations"] = Variant("i", 1)
        self.schema.get_key.return_value.range_check.side_effect = lambda value: value.value != "12h"
        self.assertEqual(set(self.prefs().targets), {"show-battery-percentage"})
        self.store.set_value.assert_not_called()

    def test_reject_unsupported_values_and_locked_keys_without_writes(self):
        prefs = self.prefs()
        self.assertFalse(prefs.change("unrelated", False))
        self.assertFalse(prefs.change("enable-animations", 1))
        self.values["clock-format"] = Variant("s", "invalid")
        self.assertFalse(prefs.change("clock-format", False))
        self.store.is_writable.return_value = False
        self.assertEqual(prefs.state("clock-show-seconds"), (False, False))
        self.assertFalse(prefs.change("clock-show-seconds", True))
        self.store.set_value.assert_not_called()

    def test_failed_and_non_sticking_writes(self):
        prefs = self.prefs()
        self.store.set_value.side_effect = [False, True, RuntimeError("private")]
        for _ in range(3):
            self.assertFalse(prefs.change("clock-show-seconds", True))
            self.assertEqual(prefs.state("clock-show-seconds"), (False, True))
        self.store.get_value.side_effect = RuntimeError("private")
        self.assertEqual(prefs.state("enable-animations"), (None, False))
        self.assertFalse(prefs.change("enable-animations", False))

    def test_ui_undoes_refusal_tracks_external_change_and_cleans_up(self):
        switches = []

        def make_switch():
            switch = Mock()
            switch.set_active.side_effect = lambda active: setattr(
                switch.get_active, "return_value", active
            )
            switches.append(switch)
            return switch

        ui = Mock()
        glib = Mock(Variant=Variant)
        glib.timeout_add_seconds.side_effect = [11, 12]
        gtk = Mock(Switch=make_switch)
        repository = SimpleNamespace(Gio=self.gio, GLib=glib, Gtk=gtk)
        self.store.connect.side_effect = [21, 22]
        now = SimpleNamespace(tm_hour=14, tm_min=2, tm_sec=3)
        build = app["build"]
        inputs = {"Path": lambda _path: Tree({}), "time": SimpleNamespace(localtime=lambda: now)}
        with (
            patch.dict(
                sys.modules, {"gi": SimpleNamespace(repository=repository), "gi.repository": repository}
            ),
            patch.dict(build.__globals__, inputs),
        ):
            root = build(ui)
            self.store.set_value.assert_not_called()
            self.assertEqual(len(switches), 4)
            switch = switches[0]
            _, changed, key = switch.connect.call_args.args
            self.assertEqual(key, "clock-format")
            self.store.set_value.side_effect = PermissionError("private")
            switch.set_active(False)
            changed(switch, None, key)
            self.assertTrue(switch.get_active())
            ui.label.return_value.set_text.assert_called_with("Couldn’t apply this change.")
            self.values[key] = Variant("s", "12h")
            _, refresh = self.store.connect.call_args.args
            refresh(self.store, key)
            self.assertFalse(switch.get_active())
            self.store.set_value.assert_called_once()
            signal, close = root.connect.call_args.args
            self.assertEqual(signal, "destroy")
            close(root)
            self.assertEqual(glib.source_remove.call_args_list, [call(11), call(12)])
            self.assertEqual(self.store.disconnect.call_args_list, [call(21), call(22)])


if __name__ == "__main__":
    unittest.main()
