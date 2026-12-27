import contextlib
import io
import json
import sys
import unittest
from pathlib import Path
from subprocess import CompletedProcess
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import preflight


FIXTURES = Path(__file__).parent / "fixtures"


def fixture(name):
    return preflight.load_record(FIXTURES / name)


class PreflightTests(unittest.TestCase):
    def test_fixture_reports_actual_booted_slot(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            result = preflight.main(["--fixture", str(FIXTURES / "akita-mp10-slot-b.json")])
        self.assertEqual(result, 0)
        self.assertIn("Android reports booted slot _b", output.getvalue())
        self.assertIn("does not prove fallback", output.getvalue())

    def test_unsupported_board_is_blocked(self):
        values = fixture("akita-mp10-slot-a.json")
        values["ro.boot.hardware.revision"] = "EVT1"
        errors, _ = preflight.validate(values)
        self.assertIn("unsupported or drifted value: ro.boot.hardware.revision", errors)

    def test_build_drift_is_blocked(self):
        values = fixture("akita-mp10-slot-a.json")
        values["ro.build.id"] = "CP4A.other"
        errors, _ = preflight.validate(values)
        self.assertIn("unsupported or drifted value: ro.build.id", errors)

    def test_missing_or_unsafe_field_is_rejected(self):
        data = json.loads((FIXTURES / "akita-mp10-slot-a.json").read_text())
        data["properties"]["ro.product.device"] = "akita\nserial=not-allowed"
        with self.assertRaises(preflight.PreflightError):
            preflight.parse_observation(data)

    def test_pair_requires_two_distinct_booted_slots(self):
        errors, _ = preflight.compare([
            fixture("akita-mp10-slot-a.json"), fixture("akita-mp10-slot-a.json")
        ])
        self.assertIn("pair must contain one Android observation from each slot", errors)

    def test_pair_blocks_property_drift(self):
        first = fixture("akita-mp10-slot-a.json")
        second = fixture("akita-mp10-slot-b.json")
        second["ro.boot.bootloader"] = "akita-17.0-old"
        errors, _ = preflight.compare([first, second])
        self.assertTrue(any("observations disagree on ro.boot.bootloader" in e for e in errors))
        self.assertTrue(any("unsupported or drifted value: ro.boot.bootloader" in e for e in errors))

    def test_pair_reports_observation_only(self):
        errors, findings = preflight.compare([
            fixture("akita-mp10-slot-a.json"), fixture("akita-mp10-slot-b.json")
        ])
        self.assertEqual(errors, [])
        self.assertIn("once from each slot", findings[0])
        self.assertIn("does not prove fallback behavior, AVB safety, or install readiness", findings[1])

    def test_live_reader_uses_only_allowlisted_single_device_getprop(self):
        calls = []
        values = fixture("akita-mp10-slot-b.json")

        def fake_run(argv, **kwargs):
            calls.append(argv)
            self.assertEqual(kwargs["timeout"], 8)
            key = argv[-1]
            return CompletedProcess(argv, 0, values[key] + "\n", "")

        observed = preflight.read_live("/fake/adb", run=fake_run)
        self.assertEqual(observed, values)
        self.assertEqual(len(calls), 9)
        self.assertEqual(calls, [["/fake/adb", "-d", "shell", "getprop", key] for key in preflight.PROPERTIES])
        self.assertTrue(all("serial" not in str(call) for call in calls))

    def test_live_mode_requires_explicit_confirmation(self):
        with patch("shutil.which", return_value="/fake/adb"), patch.object(
            preflight, "read_live", side_effect=AssertionError("must not read")
        ):
            output = io.StringIO()
            with contextlib.redirect_stderr(output):
                with self.assertRaises(SystemExit) as raised:
                    preflight.main(["--live-read-only"])
        self.assertEqual(raised.exception.code, 2)
        self.assertIn("require --confirm-android-properties-only", output.getvalue())


if __name__ == "__main__":
    unittest.main()
