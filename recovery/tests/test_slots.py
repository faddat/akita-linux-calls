# SPDX-License-Identifier: GPL-2.0-only
"""Synthetic collector records only. No device tools, archives or saved captures."""

import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import slots


# Spell out the collector's 22 keys independently of the inspector.
SYNTHETIC = {
    "product": "akita",
    "hw-revision": "MP1.0",
    "is-userspace": "no",
    "current-slot": "a",
    "unlocked": "yes",
    "secure": "yes",
    "version-bootloader": "akita-17.0-16433839",
    "slot-count": "2",
    "snapshot-update-status": "none",
    "slot-successful:a": "yes",
    "slot-unbootable:a": "no",
    "slot-retry-count:a": "0",
    "slot-successful:b": "yes",
    "slot-unbootable:b": "no",
    "slot-retry-count:b": "3",
    "battery-voltage": "4099",
    "battery-soc-ok": "yes",
    "partition-size:boot_b": "0x04000000",
    "partition-size:init_boot_b": "0x800000",
    "partition-size:vendor_boot_b": "0x4000000",
    "partition-size:vendor_kernel_boot_b": "0x0000000004000000",
    "partition-size:dtbo_b": "0x01000000",
}


class SlotTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "private-fixture.json"

    def run_record(self, data=None):
        if data is not None:
            raw = data if isinstance(data, bytes) else json.dumps(data).encode()
            self.path.write_bytes(raw)
        log = io.StringIO()
        with contextlib.redirect_stdout(log), contextlib.redirect_stderr(log):
            code = slots.main([str(self.path)])
        text = log.getvalue()
        self.assertNotIn("private-fixture", text)
        self.assertNotIn("PRIVATE_SENTINEL", text)
        self.assertNotIn("safe to flash", text.lower())
        return code, text

    def test_a_current_only_observes_metadata(self):
        code, text = self.run_record(SYNTHETIC)
        self.assertEqual(code, 0)
        self.assertIn("slot A as current", text)
        self.assertIn("Android boot from A remains unconfirmed", text)
        self.assertIn("install readiness remain unverified", text)

    def test_current_b_conflicts_even_if_both_marked_successful(self):
        code, text = self.run_record(SYNTHETIC | {"current-slot": "b"})
        self.assertEqual(code, 1)
        self.assertIn("slot B as current", text)
        self.assertIn("conflicts", text)

    def test_success_never_overrides_unbootable(self):
        for letter in "ab":
            for current in "ab":
                code, text = self.run_record(SYNTHETIC | {"current-slot": current,
                                                          f"slot-unbootable:{letter}": "yes"})
                self.assertEqual(code, 1)
                self.assertIn(f"Slot {letter.upper()} is marked unbootable", text)
                self.assertIn("successful=yes", text)
                self.assertNotIn(f"Slot {letter.upper()} is marked bootable", text)

    def test_unconfirmed_slot_and_zero_retries(self):
        for count in ("0", "1"):
            code, text = self.run_record(SYNTHETIC | {"slot-successful:a": "no", "slot-retry-count:a": count})
            self.assertEqual(code, 1)
            self.assertIn("lacks a successful boot marker", text)
            self.assertEqual("No retries remain" in text, count == "0")

    def test_profile_drift_and_untrusted_values(self):
        for key, value in {
            "product": "husky", "hw-revision": "EVT1", "secure": "no", "unlocked": "no",
            "version-bootloader": "PRIVATE_SENTINEL", "is-userspace": "yes", "slot-count": "1",
            "snapshot-update-status": "merging", "battery-soc-ok": "no", "battery-voltage": "0",
            "slot-retry-count:b": "-1", "current-slot": "_a",
        }.items():
            with self.subTest(field=key):
                self.assertEqual(self.run_record(SYNTHETIC | {key: value})[0], 1)

    def test_every_b_capacity_is_exact(self):
        for key in SYNTHETIC:
            if key.startswith("partition-size:"):
                for value in ("0x10", "0x8000000", "0x0400_0000", "67108864"):
                    with self.subTest(field=key, size=value):
                        code, text = self.run_record(SYNTHETIC | {key: value})
                        self.assertEqual(code, 1)
                        self.assertIn(key, text)

    def test_voltage_with_or_without_millivolt_unit(self):
        for value in ("4015", "4037 mV"):
            self.assertEqual(self.run_record(SYNTHETIC | {"battery-voltage": value})[0], 0)
        for value in ("0 mV", "4054 V", "3901 mV\n", "4.1 mV", "-4001 mV", "3912 mV PRIVATE_SENTINEL"):
            self.assertEqual(self.run_record(SYNTHETIC | {"battery-voltage": value})[0], 1)

    def test_missing_and_unavailable_fields(self):
        for key in SYNTHETIC:
            with self.subTest(field=key):
                partial = SYNTHETIC.copy()
                del partial[key]
                self.assertEqual(self.run_record(partial)[0], 2)
                self.assertEqual(self.run_record(SYNTHETIC | {key: "unavailable"})[0], 1)

    def test_duplicate_fields_even_if_escaped(self):
        raw = json.dumps(SYNTHETIC).encode()
        for first in (b'"current-slot":"b"', br'"slot-unbootable:\u0061":"yes"'):
            self.assertEqual(self.run_record(b"{" + first + b"," + raw[1:])[0], 2)

    def test_wrong_shape_type_encoding_or_size(self):
        for bad in ([], None, b"PRIVATE_SENTINEL", b"\xff", b" " * 17000, b"[" * 5000,
                    SYNTHETIC | {"PRIVATE_SENTINEL": "unexpected"},
                    SYNTHETIC | {"battery-soc-ok": True}, SYNTHETIC | {"slot-count": 2},
                    SYNTHETIC | {"current-slot": ["a"]}):
            with self.subTest(kind=type(bad)):
                self.assertEqual(self.run_record(b"null" if bad is None else bad)[0], 2)

    def test_missing_file_and_symlink(self):
        self.assertEqual(self.run_record()[0], 2)
        other = self.path.with_name("synthetic.json")
        other.write_text(json.dumps(SYNTHETIC))
        self.path.symlink_to(other)
        self.assertEqual(self.run_record()[0], 2)
