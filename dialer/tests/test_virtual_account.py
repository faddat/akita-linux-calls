"""Synthetic-file tests for the opt-in QEMU account consumer."""

from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import virtual_account


class VirtualAccountTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def guest(self, peer=1, *, cmdline=None, compatible=b"linux,dummy-virt\0", mac=None,
              password=None):
        root = self.base / f"guest-{len(list(self.base.iterdir()))}"
        (root / "proc").mkdir(parents=True)
        (root / "proc/cmdline").write_text(
            cmdline if cmdline is not None else f"quiet akita.lab=virt akita.peer={peer}",
            encoding="ascii",
        )
        dt = root / "proc/device-tree/compatible"
        dt.parent.mkdir(parents=True)
        dt.write_bytes(compatible)
        net = root / "sys/class/net/eth1/address"
        net.parent.mkdir(parents=True)
        net.write_text(mac or f"52:54:00:aa:77:0{peer}\n", encoding="ascii")

        account_dir = root / "run/akita-pbx-account"
        account_dir.mkdir(parents=True, mode=0o700)
        account_dir.chmod(0o700)
        account = account_dir / f"100{peer}"
        if password is None:
            password = (f"{peer:01x}" + "a" * 31).encode("ascii")
        account.write_bytes(password)
        account.chmod(0o400)
        return root, account_dir, account

    def assert_rejected(self, peer, root, phrase="virtual"):
        with self.assertRaisesRegex(ValueError, phrase):
            virtual_account.read_password(peer, root)

    def test_matching_peer_1_and_2_consume_their_one_run_password(self):
        for peer in (1, 2):
            with self.subTest(peer=peer):
                root, _account_dir, account = self.guest(peer)
                expected = (f"{peer:01x}" + "a" * 31)

                self.assertEqual(virtual_account.read_password(peer, root), expected)
                self.assertFalse(account.exists())
                with self.assertRaises(FileNotFoundError):
                    virtual_account.read_password(peer, root)

    def test_nonmatching_peer_markers_do_not_consume_an_account(self):
        root, _account_dir, account = self.guest(2)

        self.assert_rejected(1, root, "matching virtual lab guest")
        self.assertTrue(account.exists())

    def test_each_hardware_marker_is_required_and_mismatch_preserves_file(self):
        cases = (
            {"cmdline": "quiet akita.peer=1"},
            {"compatible": b"google,zuma\0"},
            {"mac": "52:54:00:aa:77:02"},
        )
        for kwargs in cases:
            with self.subTest(kwargs=kwargs):
                root, _account_dir, account = self.guest(1, **kwargs)
                self.assert_rejected(1, root, "matching virtual lab guest")
                self.assertTrue(account.exists())

    def test_unknown_peer_is_rejected_before_any_fixture_is_read(self):
        for peer in (0, 3, -1, "1", True, 1.0):
            with self.subTest(peer=peer), self.assertRaisesRegex(ValueError, "Unknown virtual handset"):
                virtual_account.read_password(peer, self.base / "does-not-exist")

    def test_directory_and_account_modes_must_match_exactly(self):
        root, account_dir, account = self.guest()
        account_dir.chmod(0o750)
        self.assert_rejected(1, root, "owner or permissions")
        self.assertTrue(account.exists())

        account_dir.chmod(0o700)
        account.chmod(0o600)
        self.assert_rejected(1, root, "owner or permissions")
        self.assertTrue(account.exists())

    def test_directory_owner_must_be_the_current_user(self):
        root, _account_dir, account = self.guest()
        current_uid = os.getuid()
        with mock.patch.object(virtual_account.os, "getuid", return_value=current_uid + 1):
            self.assert_rejected(1, root, "owner or permissions")
        self.assertTrue(account.exists())

    def test_account_file_owner_must_be_the_current_user(self):
        root, _account_dir, account = self.guest()
        real_lstat = Path.lstat

        def lstat_with_foreign_file_owner(path, *args, **kwargs):
            info = real_lstat(path, *args, **kwargs)
            if path == account:
                return types.SimpleNamespace(
                    st_uid=os.getuid() + 1,
                    st_mode=info.st_mode,
                    st_size=info.st_size,
                    st_nlink=info.st_nlink,
                )
            return info

        with mock.patch.object(Path, "lstat", lstat_with_foreign_file_owner):
            self.assert_rejected(1, root, "owner or permissions")
        self.assertTrue(account.exists())

    def test_account_file_must_be_regular_single_link_file(self):
        root, _account_dir, account = self.guest()
        alias = account.with_name("alias")
        os.link(account, alias)

        self.assert_rejected(1, root, "Invalid virtual credential")
        self.assertTrue(account.exists())
        self.assertEqual(account.stat().st_nlink, 2)

    def test_account_symlink_is_rejected_without_reading_or_unlinking_target(self):
        root, account_dir, account = self.guest()
        target = account.with_name("outside-secret")
        account.rename(target)
        account.symlink_to(target.name)

        self.assert_rejected(1, root, "owner or permissions")
        self.assertTrue(account.is_symlink())
        self.assertTrue(target.exists())
        self.assertEqual(target.stat().st_mode & 0o777, 0o400)
        self.assertEqual(account_dir.stat().st_mode & 0o777, 0o700)

    def test_account_directory_symlink_is_rejected(self):
        root, account_dir, account = self.guest()
        moved_dir = account_dir.with_name("moved-account-dir")
        account_dir.rename(moved_dir)
        account_dir.symlink_to(moved_dir.name, target_is_directory=True)

        self.assert_rejected(1, root, "owner or permissions")
        self.assertTrue(account.exists())
        self.assertTrue(account_dir.is_symlink())

    def test_malformed_password_is_never_returned_and_hex_failure_is_consumed(self):
        root, _account_dir, account = self.guest(password=b"g" * 32)

        self.assert_rejected(1, root, "Invalid virtual credential")
        self.assertFalse(account.exists())

    def test_wrong_length_is_rejected_without_returning_password(self):
        root, _account_dir, account = self.guest(password=b"a" * 31)

        self.assert_rejected(1, root, "Invalid virtual credential")
        self.assertTrue(account.exists())

    def test_credential_must_be_lowercase_hex(self):
        for value in (b"A" * 32, b"0" * 31 + b" ", b"z" * 32):
            with self.subTest(value=value):
                root, _account_dir, account = self.guest(password=value)
                self.assert_rejected(1, root, "Invalid virtual credential")
                self.assertFalse(account.exists())


if __name__ == "__main__":
    unittest.main()
