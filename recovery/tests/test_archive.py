import contextlib
import io
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import check_archive


BUILD_IDENTITY = (
    "post-build=google/akita/akita:17/CP4A.261205.008.B2/16937301:user/release-keys\n"
    "post-build-incremental=16937301\n"
)


def write_zip(path: Path, members: dict[str, bytes]) -> None:
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, data in members.items():
            archive.writestr(name, data)


def make_ota(path: Path, metadata: str = BUILD_IDENTITY) -> None:
    members = {name: b"synthetic" for name in check_archive.OTA_REQUIRED}
    members[check_archive.OTA_METADATA] = metadata.encode()
    write_zip(path, members)


def make_factory(path: Path, board: str = "akita") -> None:
    with tempfile.TemporaryDirectory() as tmp:
        image_path = Path(tmp) / "image.zip"
        image_members = {name: b"synthetic image" for name in check_archive.IMAGE_REQUIRED}
        image_members["android-info.txt"] = (
            f"require board={board}\nrequire version-bootloader={check_archive.BOOTLOADER}\n"
        ).encode()
        write_zip(image_path, image_members)
        with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr(check_archive.IMAGE_MEMBER, image_path.read_bytes())
            archive.writestr(check_archive.FACTORY_PREFIX + "flash-all.sh", b"echo not executed\n")
            archive.writestr(check_archive.FACTORY_PREFIX + "flash-all.bat", b"rem not executed\n")
            archive.writestr(check_archive.FACTORY_PREFIX + "bootloader-akita-test.img", b"synthetic")
            archive.writestr(check_archive.FACTORY_PREFIX + "radio-akita-test.img", b"synthetic")


class ArchiveCheckerTests(unittest.TestCase):
    def test_valid_ota_reports_local_hash_and_expected_identity(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "synthetic-ota.zip"
            make_ota(path)
            expected_hash = check_archive.sha256_file(io.BytesIO(path.read_bytes()))
            with patch.object(check_archive, "OTA_SIZE", path.stat().st_size), patch.object(
                check_archive, "OTA_SHA256", expected_hash
            ):
                result = check_archive.check_archive(path)
        self.assertEqual(result["kind"], "full OTA")
        self.assertEqual(result["sha256"], expected_hash)
        self.assertIn("OTA metadata identifies Akita " + check_archive.BUILD, result["findings"])

    def test_ota_wrong_build_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "synthetic-ota.zip"
            make_ota(path, BUILD_IDENTITY.replace("akita", "wrong", 1))
            fake_hash = check_archive.sha256_file(io.BytesIO(path.read_bytes()))
            with patch.object(check_archive, "OTA_SIZE", path.stat().st_size), patch.object(
                check_archive, "OTA_SHA256", fake_hash
            ):
                with self.assertRaises(check_archive.ArchiveError):
                    check_archive.check_archive(path)

    def test_valid_factory_checks_nested_members_without_executing_scripts(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "synthetic-factory.zip"
            make_factory(path)
            fake_hash = check_archive.sha256_file(io.BytesIO(path.read_bytes()))
            with patch.object(check_archive, "FACTORY_SIZE", path.stat().st_size), patch.object(
                check_archive, "FACTORY_SHA256", fake_hash
            ):
                result = check_archive.check_archive(path)
        self.assertEqual(result["kind"], "factory")
        self.assertTrue(any("flash scripts present (not executed)" in x for x in result["findings"]))

    def test_factory_wrong_board_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "synthetic-factory.zip"
            make_factory(path, board="other")
            fake_hash = check_archive.sha256_file(io.BytesIO(path.read_bytes()))
            with patch.object(check_archive, "FACTORY_SIZE", path.stat().st_size), patch.object(
                check_archive, "FACTORY_SHA256", fake_hash
            ):
                with self.assertRaises(check_archive.ArchiveError):
                    check_archive.check_archive(path)

    def test_wrong_size_is_rejected_before_identity_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "synthetic-ota.zip"
            make_ota(path)
            with self.assertRaisesRegex(check_archive.ArchiveError, "expected .* for this build"):
                check_archive.check_archive(path)

    def test_duplicate_member_names_are_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "duplicate.zip"
            with zipfile.ZipFile(path, "w") as archive:
                archive.writestr("same", b"one")
                archive.writestr("same", b"two")
            with self.assertRaisesRegex(check_archive.ArchiveError, "duplicate"):
                check_archive.check_archive(path)

    def test_cli_explicitly_distinguishes_local_hash_and_device_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "synthetic-ota.zip"
            make_ota(path)
            output = io.StringIO()
            fake_hash = check_archive.sha256_file(io.BytesIO(path.read_bytes()))
            with patch.object(check_archive, "OTA_SIZE", path.stat().st_size), patch.object(
                check_archive, "OTA_SHA256", fake_hash
            ), contextlib.redirect_stdout(output):
                result = check_archive.main([str(path)])
        self.assertEqual(result, 0)
        self.assertIn("Google-published checksum: matched", output.getvalue())
        self.assertIn("says nothing about a phone, boot slot", output.getvalue())

    def test_same_length_wrong_hash_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "synthetic-ota.zip"
            make_ota(path)
            fake_hash = check_archive.sha256_file(io.BytesIO(path.read_bytes()))
            wrong_hash = "0" * 64 if fake_hash != "0" * 64 else "1" * 64
            with patch.object(check_archive, "OTA_SIZE", path.stat().st_size), patch.object(
                check_archive, "OTA_SHA256", wrong_hash
            ):
                with self.assertRaisesRegex(check_archive.ArchiveError, "published checksum"):
                    check_archive.check_archive(path)


if __name__ == "__main__":
    unittest.main()
