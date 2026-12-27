import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

import stage_firmware


class StageFirmwareTests(unittest.TestCase):
    def test_board_specific_map_has_all_four_a3_inputs(self):
        self.assertEqual(
            set(stage_firmware.FILES),
            {
                "firmware/fw_bcmdhd.bin_4383_a3",
                "firmware/bcmdhd.cal_4383_a3",
                "firmware/bcmdhd_clm.blob_4383_a3",
                "firmware/bcmdhd_txcap.blob_4383_a3",
            },
        )
        self.assertTrue(all("google,zuma-akita" in path for path in stage_firmware.FILES.values()))
        self.assertEqual(len(set(stage_firmware.FILES.values())), 4)

    def test_extract_vendor_copies_only_vendor_entry(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            image = root / "factory.zip"
            with ZipFile(image, "w") as archive:
                archive.writestr("android-info.txt", "require board=akita\n")
                archive.writestr("vendor.img", b"vendor bytes")
            work = root / "work"
            work.mkdir()
            vendor = stage_firmware.extract_vendor(image, work)
            self.assertEqual(vendor.read_bytes(), b"vendor bytes")
            self.assertEqual(sorted(p.name for p in work.iterdir()), ["vendor.img"])

    def test_rejects_zip_without_vendor_partition(self):
        with tempfile.TemporaryDirectory() as temp:
            image = Path(temp) / "wrong.zip"
            with ZipFile(image, "w") as archive:
                archive.writestr("android-info.txt", "require board=akita\n")
                archive.writestr("boot.img", b"not vendor")
            with self.assertRaisesRegex(ValueError, "must contain vendor.img"):
                stage_firmware.extract_vendor(image, Path(temp))

    def test_rejects_factory_zip_for_another_board(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            image = root / "wrong-board.zip"
            with ZipFile(image, "w") as archive:
                archive.writestr("android-info.txt", "require board=husky\n")
                archive.writestr("vendor.img", b"not akita")
            with self.assertRaisesRegex(ValueError, "not identified for board=akita"):
                stage_firmware.extract_vendor(image, root)

    def test_stage_writes_manifest_and_source_without_overwriting(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            image = root / "vendor.img"
            image.write_bytes(b"fake ext4 fixture")
            output = root / "out"

            def fake_extract(_archive, member, target, _seven_zip):
                target.write_bytes(("from owner image: " + member).encode())

            with patch.object(stage_firmware, "extract_member", side_effect=fake_extract):
                records = stage_firmware.stage(image, output)
                self.assertEqual(len(records), 4)
                manifest = (output / "MANIFEST.sha256").read_text()
                self.assertEqual(len(manifest.splitlines()), 4)
                self.assertIn("board=google,zuma-akita", (output / "SOURCE").read_text())
                for relative, digest in records.items():
                    self.assertEqual(stage_firmware.sha256(output / relative), digest)
                with self.assertRaisesRegex(ValueError, "not empty"):
                    stage_firmware.stage(image, output)

    def test_failed_stage_leaves_no_partial_output(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            image = root / "vendor.img"
            image.write_bytes(b"fake ext4 fixture")
            output = root / "out"

            def fail(_archive, _member, _target, _seven_zip):
                raise RuntimeError("fixture failure")

            with patch.object(stage_firmware, "extract_member", side_effect=fail):
                with self.assertRaisesRegex(RuntimeError, "fixture failure"):
                    stage_firmware.stage(image, output)
            self.assertFalse(output.exists())


if __name__ == "__main__":
    unittest.main()
