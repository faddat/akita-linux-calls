import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import stage_bluetooth


class StageBluetoothTests(unittest.TestCase):
    def test_source_and_driver_destination_are_board_specific(self):
        self.assertEqual(stage_bluetooth.SOURCE_MEMBER, "firmware/brcm/BCM.hcd")
        self.assertEqual(
            stage_bluetooth.DESTINATION,
            "brcm/BCM.google,zuma-akita.hcd",
        )

    def test_stages_only_local_copy_and_manifest(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            image = root / "vendor.img"
            image.write_bytes(b"factory fixture marker")
            output = root / "out"

            def fake_vendor(_image, work):
                vendor = work / "vendor.img"
                vendor.write_bytes(b"vendor fixture")
                return vendor

            def fake_member(_vendor, member, target, _seven_zip):
                self.assertEqual(member, "firmware/brcm/BCM.hcd")
                target.write_bytes(b"opaque fixture bytes")

            with (
                patch.object(stage_bluetooth, "extract_vendor", side_effect=fake_vendor),
                patch.object(stage_bluetooth, "extract_member", side_effect=fake_member),
            ):
                digest = stage_bluetooth.stage(image, output)
            target = output / stage_bluetooth.DESTINATION
            self.assertTrue(target.is_file())
            self.assertEqual(stage_bluetooth.sha256(target), digest)
            self.assertIn(digest, (output / "MANIFEST.sha256").read_text())
            self.assertIn("board=google,zuma-akita", (output / "SOURCE").read_text())
            with self.assertRaisesRegex(ValueError, "not empty"):
                stage_bluetooth.stage(image, output)

    def test_failed_extract_leaves_no_output(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            image = root / "vendor.img"
            image.write_bytes(b"fixture")
            output = root / "out"
            with (
                patch.object(stage_bluetooth, "extract_vendor", return_value=image),
                patch.object(
                    stage_bluetooth,
                    "extract_member",
                    side_effect=RuntimeError("fixture extraction error"),
                ),
            ):
                with self.assertRaisesRegex(RuntimeError, "fixture extraction error"):
                    stage_bluetooth.stage(image, output)
            self.assertFalse(output.exists())


if __name__ == "__main__":
    unittest.main()
