# SPDX-License-Identifier: GPL-2.0-only
"""Offline regression tests for private virtual PBX staging."""
import contextlib
import hashlib
import io
from pathlib import Path
import sqlite3
import sys
import tarfile
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import virtual_pbx


class KitFixture:
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        self.kit = self.base / "kit"
        self.kit.mkdir(mode=0o700)
        self.contents = {}
        for index, name in enumerate(sorted(virtual_pbx.PAYLOADS)):
            path = self.kit / name
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            data = f"offline fixture {index}: {name}\n".encode()
            path.write_bytes(data)
            path.chmod(0o600)
            self.contents[name] = data
        self.write_manifest()

    def write_manifest(self):
        lines = [f"{hashlib.sha256(self.contents[name]).hexdigest()}  {name}\n"
                 for name in sorted(self.contents)]
        manifest = self.kit / "SHA256SUMS"
        manifest.write_text("".join(lines), encoding="ascii")
        manifest.chmod(0o600)

    def test_load_manifest_and_payload(self):
        self.assertEqual(virtual_pbx.load_kit(self.kit), self.contents)

    def test_manifest_mismatch_rejected(self):
        manifest = self.kit / "SHA256SUMS"
        manifest.write_text(manifest.read_text().replace("  ", " *", 1), encoding="ascii")
        with self.assertRaisesRegex(ValueError, "manifest"):
            virtual_pbx.load_kit(self.kit)

    def test_unlisted_file_rejected(self):
        extra = self.kit / "unexpected"
        extra.write_bytes(b"fixture")
        extra.chmod(0o600)
        with self.assertRaisesRegex(ValueError, "Unexpected"):
            virtual_pbx.load_kit(self.kit)

    def test_symlink_rejected(self):
        path = self.kit / sorted(virtual_pbx.PAYLOADS)[0]
        target = self.base / "target"
        path.rename(target)
        path.symlink_to(target)
        with self.assertRaisesRegex(ValueError, "link"):
            virtual_pbx.load_kit(self.kit)

    def test_public_permissions_rejected(self):
        (self.kit / sorted(virtual_pbx.PAYLOADS)[0]).chmod(0o644)
        with self.assertRaisesRegex(ValueError, "Unexpected"):
            virtual_pbx.load_kit(self.kit)

    def test_public_directory_mode_rejected(self):
        self.kit.chmod(0o755)
        with self.assertRaisesRegex(ValueError, "private directory"):
            virtual_pbx.load_kit(self.kit)

    def test_archive_requires_exact_kit_and_private_tokens(self):
        with self.assertRaisesRegex(ValueError, "runtime"):
            virtual_pbx.archive({}, ("a" * 32, "b" * 32))
        with self.assertRaisesRegex(ValueError, "runtime"):
            virtual_pbx.archive(self.contents, ("not-a-token", "b" * 32))

    def test_archive_members_modes_and_account_database(self):
        if (not hasattr(sqlite3.Connection, "serialize") or
                not hasattr(sqlite3.Connection, "deserialize")):
            self.skipTest("SQLite serialization unavailable")
        passwords = ("a" * 32, "b" * 32)
        bundle = virtual_pbx.archive(self.contents, passwords)
        with tarfile.open(fileobj=io.BytesIO(bundle), mode="r:") as tar:
            members = {item.name: item for item in tar.getmembers()}
            expected = virtual_pbx.PAYLOADS | {"kamailio.cfg", "auth.sqlite"}
            self.assertEqual(set(members), expected)
            for name, item in members.items():
                self.assertTrue(item.isfile())
                self.assertEqual(item.mode, 0o700 if name in virtual_pbx.EXECUTABLES else 0o600)
            config = tar.extractfile("kamailio.cfg").read()
            self.assertIn(b"listen=udp:10.77.0.3:5060", config)
            database = tar.extractfile("auth.sqlite").read()

        db = sqlite3.connect(":memory:")
        try:
            db.deserialize(database)
            self.assertEqual(db.execute(
                "SELECT username, domain, password FROM subscriber ORDER BY username"
            ).fetchall(), [
                ("1001", "10.77.0.3", passwords[0]),
                ("1002", "10.77.0.3", passwords[1]),
            ])
        finally:
            db.close()


class KitTests(KitFixture, unittest.TestCase):
    pass


class ProvisionTests(KitFixture, unittest.TestCase):
    def test_provision_success_keeps_tokens_out_of_commands_and_logs(self):
        tokens = ("c" * 32, "d" * 32)
        ssh = Mock(side_effect=[
            SimpleNamespace(returncode=0, stdout=b"AKITA_PBX_READY\n"),
            SimpleNamespace(returncode=0, stdout=b"AKITA_PBX_ACCOUNT\n"),
            SimpleNamespace(returncode=0, stdout=b"AKITA_PBX_ACCOUNT\n"),
        ])
        output = io.StringIO()
        with patch.object(virtual_pbx.secrets, "token_hex", side_effect=tokens):
            with contextlib.redirect_stdout(output):
                virtual_pbx.provision(self.contents, ssh)

        self.assertEqual(ssh.call_count, 3)
        calls = ssh.call_args_list
        self.assertEqual([call.args[0] for call in calls], ["one", "one", "two"])
        self.assertEqual(calls[1].kwargs["input"], tokens[0].encode("ascii"))
        self.assertEqual(calls[2].kwargs["input"], tokens[1].encode("ascii"))
        commands = repr([(call.args[0], call.args[1]) for call in calls]).encode()
        visible = commands + output.getvalue().encode()
        for token in tokens:
            self.assertNotIn(token.encode(), visible)
        self.assertIn("started in guest RAM", output.getvalue())

    def test_provisional_server_failure_is_generic(self):
        token = "e" * 32
        ssh = Mock(return_value=SimpleNamespace(returncode=1, stdout=b"startup failed"))
        output = io.StringIO()
        with patch.object(virtual_pbx.secrets, "token_hex", side_effect=(token, "f" * 32)):
            with contextlib.redirect_stdout(output):
                with self.assertRaisesRegex(RuntimeError, "Virtual PBX startup failed") as error:
                    virtual_pbx.provision(self.contents, ssh)
        self.assertEqual(ssh.call_count, 1)
        self.assertNotIn(token, str(error.exception) + output.getvalue())
        command_text = repr(ssh.call_args.args[1])
        self.assertNotIn(token, command_text)

    def test_provisional_account_failure_is_generic(self):
        token = "1" * 32
        ssh = Mock(side_effect=[
            SimpleNamespace(returncode=0, stdout=b"AKITA_PBX_READY\n"),
            SimpleNamespace(returncode=1, stdout=b"account failed"),
        ])
        output = io.StringIO()
        with patch.object(virtual_pbx.secrets, "token_hex", side_effect=(token, "2" * 32)):
            with contextlib.redirect_stdout(output):
                with self.assertRaisesRegex(RuntimeError, "Virtual SIP account setup failed") as error:
                    virtual_pbx.provision(self.contents, ssh)
        self.assertEqual(ssh.call_count, 2)
        self.assertNotIn(token, str(error.exception) + output.getvalue())
        self.assertNotIn(token, repr(ssh.call_args.args[1]))


if __name__ == "__main__":
    unittest.main()
