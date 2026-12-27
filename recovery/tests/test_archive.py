import base64
import contextlib
import hashlib
import io
import struct
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import check_archive


BUILD_IDENTITY = (
    "pre-device=akita\n"
    "ota-type=AB\n"
    "post-build=google/akita/akita:17/CP4A.261205.008.B2/16937301:user/release-keys\n"
    "post-build-incremental=16937301\n"
    "post-security-patch-level=2026-12-05\n"
)
MANIFEST = b"synthetic manifest"
SIGNATURE = b"placeholder"
PREFIX = struct.pack(">4sQQI", b"CrAU", 2, len(MANIFEST), len(SIGNATURE)) + MANIFEST
PAYLOAD = PREFIX + SIGNATURE + b"synthetic update body"


def properties(payload: bytes = PAYLOAD, prefix: bytes = PREFIX) -> str:
    def digest(data: bytes) -> str:
        return base64.b64encode(hashlib.sha256(data).digest()).decode("ascii")

    return (
        f"FILE_HASH={digest(payload)}\nFILE_SIZE={len(payload)}\n"
        f"METADATA_HASH={digest(prefix)}\nMETADATA_SIZE={len(prefix)}\n"
    )


def write_zip(path: Path, members: dict[str, bytes]) -> None:
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, data in members.items():
            archive.writestr(name, data)


def make_ota(path: Path, metadata: str = BUILD_IDENTITY, payload: bytes = PAYLOAD,
             props: str = properties()) -> None:
    members = {name: b"synthetic" for name in check_archive.OTA_REQUIRED}
    members[check_archive.OTA_METADATA] = metadata.encode()
    members["payload_properties.txt"] = props.encode()
    members["payload.bin"] = payload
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
    def check_synthetic(self, **changes):
        # Pin the mutated fixture as the outer archive to exercise the inner checks.
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "synthetic-ota.zip"
            make_ota(path, **changes)
            with patch.multiple(check_archive, OTA_SIZE=path.stat().st_size,
                                OTA_SHA256=hashlib.sha256(path.read_bytes()).hexdigest()):
                return check_archive.check_archive(path)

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
        self.assertTrue(any("metadata prefix" in line for line in result["findings"]))

    def test_exact_ota_metadata(self):
        for field in BUILD_IDENTITY.splitlines(keepends=True):
            for replacement in ("", "fake-" + field, field.rstrip() + "-extra\n", field + field):
                with self.subTest(field=field, replacement=replacement), self.assertRaises(check_archive.ArchiveError):
                    self.check_synthetic(metadata=BUILD_IDENTITY.replace(field, replacement))
        for field in ("pre-device=husky", "ota-type=BLOCK", "post-security-patch-level=2026-12-01"):
            key = field.split("=")[0]
            line = next(row for row in BUILD_IDENTITY.splitlines() if row.startswith(key + "="))
            with self.subTest(field=field), self.assertRaisesRegex(check_archive.ArchiveError, key):
                self.check_synthetic(metadata=BUILD_IDENTITY.replace(line, field))

    def test_downgrade_wipe_and_incremental_fields(self):
        for field in ("ota-downgrade", "spl-downgrade", "ota-wipe", "pre-build", "pre-build-incremental"):
            with self.subTest(field=field), self.assertRaisesRegex(check_archive.ArchiveError, "precondition"):
                self.check_synthetic(metadata=BUILD_IDENTITY + field + "=yes\n")

    def test_malformed_ota_metadata(self):
        for bad in (" OTA-WIPE=yes", "OTA-WIPE=yes", "ota-wipe =yes", "ota-wipe=", "ota-wipe"):
            with self.subTest(field=bad), self.assertRaisesRegex(check_archive.ArchiveError, "malformed"):
                self.check_synthetic(metadata=BUILD_IDENTITY + bad + "\n")

    def test_malformed_or_duplicate_properties(self):
        props = properties()
        for bad in (props + "FILE_SIZE=1\n", props + "POWERWASH=1\n", props + "broken\n",
                    props.replace("FILE_HASH=", "FILE_HASH ="), props.replace("=\n", "\n")):
            with self.subTest(bad=bad), self.assertRaises(check_archive.ArchiveError):
                self.check_synthetic(props=bad)
        for line in props.splitlines(keepends=True):
            with self.subTest(line=line), self.assertRaisesRegex(check_archive.ArchiveError, "missing"):
                self.check_synthetic(props=props.replace(line, ""))

    def test_property_values_must_be_exact(self):
        for line in properties().splitlines():
            key, _, value = line.partition("=")
            replacement = "0" + value if key.endswith("_SIZE") else value.swapcase()
            with self.subTest(key=key), self.assertRaisesRegex(check_archive.ArchiveError, key):
                self.check_synthetic(props=properties().replace(line, f"{key}={replacement}"))

    def test_payload_mutations(self):
        for offset, field in ((24, "METADATA_HASH"), (len(PREFIX), "FILE_HASH"), (-1, "FILE_HASH")):
            data = bytearray(PAYLOAD)
            data[offset] ^= 1
            with self.subTest(offset=offset), self.assertRaisesRegex(check_archive.ArchiveError, field):
                self.check_synthetic(payload=bytes(data))
        with self.assertRaisesRegex(check_archive.ArchiveError, "FILE_SIZE"):
            self.check_synthetic(payload=PAYLOAD[:-1])

    def test_metadata_boundary_from_header(self):
        # A self-consistent prefix hash must still cover exactly the complete manifest.
        for wrong in (PREFIX[:-1], PREFIX + SIGNATURE, PAYLOAD):
            with self.subTest(size=len(wrong)), self.assertRaisesRegex(check_archive.ArchiveError, "METADATA_SIZE"):
                self.check_synthetic(props=properties(prefix=wrong))
        for bad in (
            b"CrAU", b"oops" + PAYLOAD[4:], struct.pack(">4sQQI", b"CrAU", 1, 1, 1) + b"data",
            struct.pack(">4sQQI", b"CrAU", 2, 1 << 60, 1) + b"data",
            struct.pack(">4sQQI", b"CrAU", 2, 1, 0) + b"data", PREFIX + SIGNATURE[:-1],
        ):
            with self.subTest(size=len(bad)), self.assertRaises(check_archive.ArchiveError):
                self.check_synthetic(payload=bad, props=properties(bad))

    def test_payload_streamed_once_in_bounded_reads(self):
        data = PAYLOAD + b"z" * (2 * check_archive.CHUNK_SIZE)
        read = zipfile.ZipExtFile.read
        total = 0

        def measured(stream, n=-1):
            nonlocal total
            if stream.name == "payload.bin":
                self.assertTrue(0 < n <= check_archive.CHUNK_SIZE)
                block = read(stream, n)
                total += len(block)
                return block
            return read(stream, n)

        with patch.object(zipfile.ZipExtFile, "read", measured):
            self.check_synthetic(payload=data, props=properties(data))
        self.assertEqual(total, len(data))

    def test_crc_checked_on_payload_and_other_members(self):
        original = zipfile.ZipFile.open
        for target in ("payload.bin", "META-INF/com/android/otacert"):
            def wrong_crc(archive, name, *args, **kwargs):
                if archive.mode == "r":
                    info = name if isinstance(name, zipfile.ZipInfo) else archive.getinfo(name)
                    if info.filename == target:
                        info.CRC ^= 1
                return original(archive, name, *args, **kwargs)

            with self.subTest(target=target), patch.object(zipfile.ZipFile, "open", wrong_crc):
                with self.assertRaises(check_archive.ArchiveError):
                    self.check_synthetic()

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
                with self.assertWarnsRegex(UserWarning, "Duplicate name"):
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
                with patch.object(zipfile.ZipFile, "open", side_effect=AssertionError("read before Google hash")), \
                        self.assertRaisesRegex(check_archive.ArchiveError, "published checksum"):
                    check_archive.check_archive(path)


if __name__ == "__main__":
    unittest.main()
