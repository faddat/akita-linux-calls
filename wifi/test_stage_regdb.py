"""Offline tests with ephemeral signers. Production files are never needed."""

import hashlib
from pathlib import Path
import ssl
import stat
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import stage_regdb


def openssl(*args):
    subprocess.run(["openssl", *args], stdin=subprocess.DEVNULL, capture_output=True,
                   check=True, timeout=30)


def cert_pin(cert):
    der = ssl.PEM_cert_to_DER_cert(cert.read_text(encoding="ascii"))
    return hashlib.sha256(der).hexdigest()


class RegulatoryDatabaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temporary = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temporary.cleanup)
        root = Path(temporary.name)
        cls.signer = root / "signer.pem"
        cls.other = root / "other.pem"
        # Same issuer and serial, different key. The CMS includes the real signer.
        for cert in (cls.signer, cls.other):
            openssl("req", "-x509", "-newkey", "rsa:2048", "-noenc", "-days", "1",
                    "-subj", "/CN=fixture", "-set_serial", "7", "-keyout",
                    cert.with_suffix(".key"), "-out", cert)
        data = root / "regulatory.db"
        data.write_bytes(b"binary fixture\x00\n\x80\r\n")
        signature = root / "regulatory.db.p7s"
        openssl("cms", "-sign", "-binary", "-inform", "DER", "-outform", "DER",
                "-md", "sha256", "-signer", cls.signer, "-inkey", root / "signer.key",
                "-in", data, "-out", signature)
        cls.fixture = {path.name: path.read_bytes() for path in (data, signature)}
        cls.pins = {name: hashlib.sha256(value).hexdigest() for name, value in cls.fixture.items()}

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / "in"
        self.source.mkdir()
        for name, data in self.fixture.items():
            (self.source / name).write_bytes(data)
        self.output = self.root / "out"

    def stage_fixture(self, cert=None, trusted=None, pins=None):
        with (patch.object(stage_regdb, "SHA256", pins or self.pins),
              patch.object(stage_regdb, "WENS_DER_SHA256", cert_pin(trusted or self.signer))):
            return stage_regdb.stage(self.source, cert or self.signer, self.output)

    def test_private_output_and_deterministic_manifest(self):
        # PEM line endings are unrelated to the DER identity.
        pem = self.root / "crlf.pem"
        pem.write_bytes(self.signer.read_bytes().replace(b"\n", b"\r\n"))
        self.assertEqual(self.stage_fixture(cert=pem), self.pins)
        self.assertEqual(stat.S_IMODE(self.output.stat().st_mode), 0o700)
        self.assertEqual({p.name for p in self.output.iterdir()}, {*self.fixture, "MANIFEST.sha256"})
        for name, data in self.fixture.items():
            self.assertEqual((self.source / name).read_bytes(), data)
            self.assertEqual((self.output / name).read_bytes(), data)
        for item in self.output.iterdir():
            self.assertEqual(stat.S_IMODE(item.stat().st_mode), 0o600)
        self.assertEqual((self.output / "MANIFEST.sha256").read_text(),
                         "".join(f"{sha}  {name}\n" for name, sha in self.pins.items()))

    def test_production_pins_reject_fixtures(self):
        with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
            stage_regdb.stage(self.source, self.signer, self.output)
        with self.assertRaisesRegex(ValueError, "Wrong.*signer"):
            stage_regdb._canonical_certificate(self.signer.read_bytes())
        self.assertFalse(self.output.exists())

    def test_each_file_is_pinned_independently(self):
        for name, data in self.fixture.items():
            with self.subTest(name=name):
                (self.source / name).write_bytes(data + b"x")
                with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
                    self.stage_fixture()
                self.assertFalse(self.output.exists())
                (self.source / name).write_bytes(data)

    def test_untrusted_or_bundled_certificate(self):
        with self.assertRaisesRegex(ValueError, "Wrong.*signer"):
            self.stage_fixture(cert=self.other)
        mixed = self.root / "bundle.pem"
        mixed.write_bytes(self.signer.read_bytes() + self.other.read_bytes())
        with self.assertRaises(ValueError):
            self.stage_fixture(cert=mixed)
        self.assertFalse(self.output.exists())

    def test_cms_rejects_embedded_signer_with_different_key(self):
        with self.assertRaisesRegex(ValueError, "CMS verification failed"):
            self.stage_fixture(cert=self.other, trusted=self.other)
        self.assertFalse(self.output.exists())

    def test_cms_detects_wrong_content_after_checksum_gate(self):
        changed = b"another payload"
        (self.source / "regulatory.db").write_bytes(changed)
        pins = {**self.pins, "regulatory.db": hashlib.sha256(changed).hexdigest()}
        with self.assertRaisesRegex(ValueError, "CMS verification failed"):
            self.stage_fixture(pins=pins)
        self.assertFalse(self.output.exists())

    def test_unavailable_openssl_cleans_new_directory(self):
        with patch.object(stage_regdb.subprocess, "run", side_effect=FileNotFoundError):
            with self.assertRaises(FileNotFoundError):
                self.stage_fixture()
        self.assertFalse(self.output.exists())

    def test_existing_output_or_symlink_is_never_reused(self):
        self.output.mkdir()
        with self.assertRaises(FileExistsError):
            self.stage_fixture()
        self.assertEqual(list(self.output.iterdir()), [])
        self.output.rmdir()
        self.output.symlink_to(self.source, target_is_directory=True)
        with self.assertRaises(FileExistsError):
            self.stage_fixture()
        self.assertTrue(self.output.is_symlink())
        self.assertEqual({p.name: p.read_bytes() for p in self.source.iterdir()}, self.fixture)

    def test_input_symlink_rejected(self):
        target = self.source / "regulatory.db"
        moved = target.rename(self.root / "original")
        target.symlink_to(moved)
        with self.assertRaises(OSError):
            self.stage_fixture()
        self.assertFalse(self.output.exists())


if __name__ == "__main__":
    unittest.main()
