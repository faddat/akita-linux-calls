# SPDX-License-Identifier: GPL-2.0-only
"""Offline launcher tests. Only synthetic pack files and temporary folders are real."""

from contextlib import ExitStack, redirect_stderr, redirect_stdout
import hashlib
import io
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, Mock, call, patch


with patch.object(sys, "path", [str(Path(__file__).resolve().parents[1]), *sys.path]):
    from compact.desk import upload


PACK = b"hsqs" + bytes(upload.transfer.MIN_SIZE - 4)
DIGEST = hashlib.sha256(PACK).hexdigest()
PORTS = (48101, 48102)


def stream():
    conn = MagicMock()
    conn.__enter__.return_value = conn
    return conn


class Launcher(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.root = Path(self.stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.path = self.root / "apps.sqfs"
        self.path.write_bytes(PACK)
        self.path.chmod(0o600)
        self.boot = self.root / "boot"
        self.boot.mkdir(mode=0o700)
        for name in upload.preview.INPUTS:
            artifact = self.boot / name
            artifact.write_bytes(b"fixture")
            artifact.chmod(0o600)

        def replace(obj, name, *args, **kwargs):
            return self.stack.enter_context(patch.object(obj, name, *args, **kwargs))

        # main() is a process entry point. Never change the test runner's state.
        self.signal = replace(upload.signal, "signal")
        self.mask = replace(upload.os, "umask")
        self.limit = replace(upload.resource, "setrlimit")
        replace(upload.sys, "stdin", io.StringIO())
        self.out, self.err = io.StringIO(), io.StringIO()
        self.now = 0
        replace(upload, "time", SimpleNamespace(monotonic=lambda: self.now, sleep=self.advance))

        self.children, self.work = [], []
        self.popen = replace(upload.subprocess, "Popen", side_effect=self.launch)
        self.link = replace(upload.preview, "wait_for_link")
        replace(upload.preview, "accelerator", return_value="hvf")
        self.ports = replace(upload, "ports_for", side_effect=lambda n: PORTS[:n])
        replace(upload.socket, "socket", side_effect=AssertionError("unexpected live socket"))
        self.connect = replace(upload.socket, "create_connection", side_effect=lambda *a, **kw: stream())
        self.usb = replace(upload.mac, "connect", return_value=stream())
        self.send = replace(upload.transfer, "send", side_effect=self.receipt)

    def advance(self, seconds):
        self.now += seconds
        self.assertLess(self.now, 1000, "unbounded retry")

    def launch(self, argv, *, cwd, stdin, stdout, stderr):
        self.assertTrue(cwd.is_dir() and cwd != self.boot)
        self.assertEqual(cwd.stat().st_mode & 0o777, 0o700)
        self.assertEqual((stdin, stdout, stderr), (upload.subprocess.DEVNULL,) * 3)
        if self.children:
            self.link.assert_called_once_with(cwd, self.children[0])
        self.work.append(cwd)
        (cwd / "disposable").write_bytes(b"test")
        child = Mock(returncode=None)
        child.poll.side_effect = lambda: child.returncode
        child.terminate.side_effect = lambda: setattr(child, "returncode", -15)
        self.children.append(child)
        return child

    def receipt(self, sock, src, size, digest, *, timeout):
        self.assertEqual((size, digest, src.tell()), (len(PACK), DIGEST, 0))
        self.assertEqual(src.read(4), b"hsqs")
        self.assertGreater(timeout, 0)

    def cli(self, *options, path=None, digest=DIGEST):
        with redirect_stdout(self.out), redirect_stderr(self.err):
            return upload.main([*options, str(self.path if path is None else path), digest])

    def no_contact(self):
        for mock in (self.ports, self.popen, self.link, self.connect, self.usb, self.send):
            mock.assert_not_called()

    def cleaned(self, count):
        self.assertEqual(len(self.children), count)
        self.assertEqual(len(set(self.work)), 1)
        self.assertFalse(self.work[0].exists())
        for child in self.children:
            child.terminate.assert_called_once_with()
            child.wait.assert_called()
        for invocation in self.send.call_args_list:
            self.assertTrue(invocation.args[1].closed)

    def refused_source(self, path=None, digest=DIGEST):
        for options in (("--usb",), ("--preview", str(self.boot), "--headless")):
            with self.subTest(options=options), self.assertRaises(SystemExit) as error:
                self.cli(*options, path=path, digest=digest)
            self.assertNotEqual(error.exception.code, 0)
            self.assertNotIn(str(self.root), str(error.exception))
            self.assertNotIn(DIGEST, str(error.exception))
            self.no_contact()

    def test_refuse_symlink_parent_link_and_hardlink(self):
        alias = self.root / "alias"
        alias.symlink_to(self.path)
        self.refused_source(alias)
        directory = self.root / "directory"
        directory.symlink_to(self.root, target_is_directory=True)
        self.refused_source(directory / self.path.name)
        os.link(self.path, self.root / "other")
        self.refused_source()

    def test_refuse_wrong_permissions_owner_path_and_size(self):
        self.refused_source(self.root / "absent")
        self.refused_source(self.boot)
        self.refused_source(Path("relative.sqfs"))
        for mode in (0o400, 0o640, 0o644, 0o700):
            self.path.chmod(mode)
            self.refused_source()
        self.path.chmod(0o600)
        with patch.object(upload.os, "getuid", return_value=os.getuid() + 1):
            self.refused_source()
        with patch.object(upload.transfer, "MAX_SIZE", len(PACK) - 1):
            self.refused_source()
        self.path.write_bytes(b"hsqs")
        self.refused_source(digest=hashlib.sha256(b"hsqs").hexdigest())

    def test_refuse_bad_digest_or_magic(self):
        for bad in ("0" * 64, DIGEST.upper(), DIGEST + "\n", DIGEST[:-1], "x" * 64):
            self.refused_source(digest=bad)
        bad_pack = b"test" + PACK[4:]
        self.path.write_bytes(bad_pack)
        self.refused_source(digest=hashlib.sha256(bad_pack).hexdigest())

    def test_refuse_missing_mode_and_incompatible_flags_before_side_effects(self):
        preview = ("--preview", str(self.boot))
        for options in ((), ("--pair",), ("--headless",), ("--us",), ("--usb", "--pair"),
                        ("--usb", "--headless"), ("--usb", *preview), (*preview, "--usb"),
                        ("--usb", "--interface", "en8", "--interface=en9"),
                        (*preview, "--headless", "--interface", "en9"), preview):
            with self.subTest(options=options), self.assertRaises(SystemExit) as error:
                self.cli(*options)
            self.assertEqual(error.exception.code, 2)
        self.no_contact()
        self.signal.assert_not_called()
        self.mask.assert_not_called()
        self.limit.assert_not_called()

    def test_usb_explicit_interface_and_automatic_selection(self):
        for options, selected in ((("--interface", "en9"), "en9"), ((), None)):
            self.usb.reset_mock()
            self.send.reset_mock()
            self.assertEqual(self.cli("--usb", *options), 0)
            self.usb.assert_called_once_with(selected)
            self.send.assert_called_once()
            self.assertIs(self.send.call_args.args[0], self.usb.return_value)
            self.assertTrue(self.send.call_args.args[1].closed)
            self.usb.return_value.__exit__.assert_called_once()
        self.assertNotIn(DIGEST, self.out.getvalue())
        self.ports.assert_not_called()
        self.connect.assert_not_called()
        self.popen.assert_not_called()

    def test_usb_failed_transfer_closes_and_does_not_claim_success(self):
        self.send.side_effect = upload.transfer.TransferError()
        with self.assertRaises(SystemExit):
            self.cli("--usb")
        self.usb.return_value.__exit__.assert_called_once()
        self.assertTrue(self.send.call_args.args[1].closed)
        self.assertNotIn("acknowledged", self.out.getvalue())
        self.popen.assert_not_called()

    def test_headless_pair_uses_separate_files_then_removes_workdir(self):
        self.assertEqual(self.cli("--preview", str(self.boot), "--pair", "--headless"), 0)
        self.ports.assert_called_once_with(2)
        self.usb.assert_not_called()
        self.assertEqual(self.send.call_count, 2)
        self.assertIsNot(self.send.call_args_list[0].args[1], self.send.call_args_list[1].args[1])
        self.connect.assert_has_calls([call(("127.0.0.1", p), timeout=1) for p in PORTS], any_order=True)
        for invocation in self.popen.call_args_list:
            argv = invocation.args[0]
            self.assertEqual(argv[argv.index("-display") + 1], "none")
        self.assertNotIn("PIN", self.out.getvalue())
        self.cleaned(2)

    def test_failed_transfer_stops_both_children_and_removes_workdir(self):
        def fail(*args, **kwargs):
            self.now = 300
            raise upload.transfer.TransferError()

        self.send.side_effect = fail
        with self.assertRaises(SystemExit):
            self.cli("--preview", str(self.boot), "--headless", "--pair")
        self.send.assert_called()
        self.assertNotIn("verified and mounted", self.out.getvalue())
        self.cleaned(2)

    def test_interrupted_pair_start_cleans_first_child_before_upload(self):
        self.link.side_effect = KeyboardInterrupt
        self.assertEqual(self.cli("--preview", str(self.boot), "--headless", "--pair"), 130)
        self.connect.assert_not_called()
        self.send.assert_not_called()
        self.cleaned(1)

    def test_retry_then_headless_single_success(self):
        conn = stream()
        self.connect.side_effect = [ConnectionRefusedError(), conn]
        self.assertEqual(self.cli("--preview", str(self.boot), "--headless"), 0)
        self.assertEqual(self.connect.call_count, 2)
        self.send.assert_called_once()
        conn.setblocking.assert_called_once_with(True)
        conn.__exit__.assert_called_once()
        self.link.assert_not_called()
        self.cleaned(1)

    def test_no_upload_when_either_child_exited(self):
        live, exited = Mock(), Mock()
        live.poll.return_value = None
        exited.poll.return_value = 0
        with self.assertRaises(RuntimeError):
            upload.send_virtual(PORTS[0], io.BytesIO(PACK), len(PACK), DIGEST, [live, exited], deadline=1)
        self.connect.assert_not_called()
        self.send.assert_not_called()

    def test_no_upload_when_exit_or_deadline_races_connect(self):
        for exit_during_connect in (True, False):
            child, conn = Mock(), stream()
            child.poll.return_value = None
            self.now = 0

            def connect(*args, **kwargs):
                if exit_during_connect:
                    child.poll.return_value = 1
                else:
                    self.now = 1
                return conn

            self.connect.side_effect = connect
            with self.subTest(exit=exit_during_connect), self.assertRaises(RuntimeError):
                upload.send_virtual(PORTS[0], io.BytesIO(PACK), len(PACK), DIGEST, [child], deadline=1)
            conn.__exit__.assert_called_once()
            self.send.assert_not_called()


if __name__ == "__main__":
    unittest.main()
