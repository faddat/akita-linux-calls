# SPDX-License-Identifier: GPL-2.0-only
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from inspect_power import inspect


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.zone = self.root / "class/thermal/thermal_zone1"
        self.battery = self.root / "class/power_supply/max170xx_battery"
        self.zone.mkdir(parents=True)
        self.battery.mkdir(parents=True)

    @staticmethod
    def put(path, **attrs):
        for name, val in attrs.items():
            (path / name).write_text(f"{val}\n", encoding="ascii")

    def test_units_and_bindings(self):
        self.put(
            self.zone,
            type="big-thermal",
            temp=43000,
            mode="enabled",
            trip_point_0_type="critical",
            trip_point_0_temp=90000,
            trip_point_1_type="passive",
            trip_point_1_temp=70000,
            cdev0_trip_point=1,
        )
        self.put(
            self.battery,
            type="Battery",
            temp=220,
            capacity=55,
            current_now=-127,
            voltage_now=3900000,
            status="Discharging",
        )
        report = inspect(self.root)
        (zone,) = report["thermal"]["big-thermal"]
        self.assertTrue(zone["critical_trip_observed"])
        self.assertTrue(zone["passive_binding_observed"])
        self.assertEqual(zone["temp_millicelsius"], 43000)
        self.assertEqual(report["battery"]["temp_decicelsius"], 220)
        self.assertTrue(report["battery"]["matches_reported_akita_default"])
        self.assertEqual(report["battery"]["current_microamps"], -127)
        self.assertFalse(report["protection_verified"])

    def test_absence_and_malformed_values(self):
        self.assertIsNone(inspect(self.root)["battery"])
        self.put(
            self.zone,
            type="gpu-thermal",
            temp="123\n456",
            mode="disabled",
            trip_point_0_type="passive",
            trip_point_0_temp=70000,
            cdev0_trip_point=2,
        )
        self.put(
            self.battery,
            type="Battery",
            status="private",
            capacity=101,
            temp="0" * 512,
            serial_number="private",
        )
        report = inspect(self.root)
        self.assertNotIn("private", json.dumps(report))
        self.assertEqual(report["thermal"]["little-thermal"], [])
        (zone,) = report["thermal"]["gpu-thermal"]
        self.assertIsNone(zone["temp_millicelsius"])
        self.assertFalse(zone["passive_binding_observed"])
        self.assertEqual(zone["mode"], "disabled")
        self.assertTrue(all(val is None for val in report["battery"].values()))

    def test_duplicates_and_links(self):
        self.put(self.zone, type="mid-thermal")
        sibling = self.zone.with_name("thermal_zone7")
        sibling.mkdir()
        self.put(sibling, type="mid-thermal", temp=41000)
        (self.zone / "temp").symlink_to(sibling / "temp")
        sibling.with_name("thermal_zone8").symlink_to(sibling)
        first, second = inspect(self.root)["thermal"]["mid-thermal"]
        self.assertIsNone(first["temp_millicelsius"])
        self.assertEqual(second["temp_millicelsius"], 41000)

    def test_reject_non_tree(self):
        with self.assertRaises(ValueError):
            inspect(self.zone)
