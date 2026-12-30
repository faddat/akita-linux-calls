# SPDX-License-Identifier: GPL-2.0-only
"""Offline Mac preview tests. The only live streams are synthetic pipes in this process."""

import base64
from contextlib import redirect_stderr, redirect_stdout
import hashlib
import io
import json
import os
from pathlib import Path
import select
import stat
import subprocess
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


with patch.object(sys, "path", [str(Path(__file__).resolve().parents[1]), *sys.path]):
    from compact.desk import mac_preview as app


PACK = b"hsqs" + bytes(app.upload.transfer.MIN_SIZE - 4)
DIGEST = hashlib.sha256(PACK).hexdigest()
PNG = b"\x89PNG\r\n\x1a\nsynthetic frame"
ACK = b'{"return":{}}\r\n'
EVENT = b'{"event":"RESUME"}\r\n'
GUEST = b"mm1." + base64.urlsafe_b64encode(bytes(range(32)) + b"\x0a\x4d\x00\x01\x9c\x40" + b"T" * 16)
LOCAL = app.host_chat._local_invite(GUEST.decode(), 52123)


class MacPreview(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.reader = self.root / "ReadInvite"
        self.reader.write_bytes(b"fixture only")
        self.reader.chmod(0o700)
        self.pack = self.root / "apps.sqfs"
        self.pack.write_bytes(PACK)
        self.pack.chmod(0o600)
        for name in app.preview.INPUTS:
            path = self.root / name
            path.write_bytes(b"fixture")
            path.chmod(0o600)

        def replace(obj, name, *args, **kw):
            return self.enterContext(patch.object(obj, name, *args, **kw))

        replace(app.signal, "signal")
        replace(app.os, "umask")
        replace(app.resource, "setrlimit")
        replace(app.sys, "platform", "darwin")
        replace(app.preview, "accelerator", return_value="hvf")
        for fn in ("socket", "socketpair", "create_connection"):
            replace(app.peer.socket, fn, side_effect=AssertionError("unexpected socket"))
        self.ports = replace(app.upload, "ports_for", return_value=(48101,))
        self.send = replace(app.upload, "send_virtual")
        self.session = Mock(done=threading.Event())
        self.session.share.return_value = LOCAL
        self.channel = Mock()
        self.channel.fileno.return_value = 47
        self.pair = replace(app.peer, "private_pair").return_value
        self.pair.__enter__.return_value = self.session, self.channel

        self.input = io.StringIO("\n\n")
        self.out, self.err = io.StringIO(), io.StringIO()
        for fd, stream in enumerate((self.input, self.out), 100):
            stream.fileno = Mock(return_value=fd)
            stream.isatty = Mock(return_value=True)
        replace(sys, "stdin", self.input)
        replace(os, "ttyname", return_value="/synthetic/tty")
        self.foreground = replace(os, "tcgetpgrp", return_value=123)
        replace(os, "getpgrp", return_value=123)
        self.flush = replace(app.termios, "tcflush")
        replace(app.host_chat, "select", SimpleNamespace(select=lambda *_: ([self.input], [], [])))

        # Simulate QMP over an anonymous pipe. Never wait on an actual timeout.
        rd, wr = os.pipe()
        self.child = Mock()
        self.child.stdout = self.enterContext(os.fdopen(rd, "rb", buffering=0))
        self.feed = self.enterContext(os.fdopen(wr, "wb", buffering=0))
        self.child.poll.return_value = None
        self.child.stdin.write.side_effect = self.command
        self.popen = replace(subprocess, "Popen", side_effect=self.launch)
        self.read_qr = replace(subprocess, "run", side_effect=self.decode)
        replace(app, "select", SimpleNamespace(select=self.ready))
        self.greeting = b'{"QMP":{}}\r\n'
        self.answer = EVENT + ACK
        self.frame = PNG
        self.commands, self.frames = [], []
        self.allow_display = False
        self.compact = False

    def tearDown(self):
        self.assertNotIn(GUEST.decode(), self.out.getvalue() + self.err.getvalue())
        self.assertNotIn("mm1.", self.err.getvalue())
        if not self.allow_display:
            self.assertNotIn("mm1.", self.out.getvalue())
            self.assertNotIn("\x1b[?1049h", self.out.getvalue())

    def launch(self, argv, *, cwd, pass_fds, bufsize, stdin, stdout, stderr):
        self.assertEqual(argv[argv.index("-qmp") + 1], "stdio")
        self.assertIn("socket,id=lan,fd=47" if self.compact else "socket,id=link,fd=47", argv)
        self.assertEqual((pass_fds, bufsize), ((47,), 0))
        self.assertEqual((stdin, stdout, stderr), (subprocess.PIPE, subprocess.PIPE, subprocess.DEVNULL))
        self.assertEqual(cwd.stat().st_mode & 0o777, 0o700)
        self.work = cwd
        self.feed.write(self.greeting)
        return self.child

    def ready(self, readers, writers, errors, timeout):
        self.assertTrue(0 < timeout <= 20)
        self.assertEqual(readers[0], self.child.stdout.fileno())
        return select.select(readers, writers, errors, 0)

    def command(self, wire):
        request = json.loads(wire)
        self.commands.append(request["execute"])
        if request["execute"] == "qmp_capabilities":
            self.feed.write(ACK)
        else:
            self.assertEqual(request, {"execute": "screendump", "arguments": {
                "filename": "frame.pipe", "format": "png"}})
            self.assertGreaterEqual(self.input.tell(), self.commands.count("screendump"))
            path = self.work / "frame.pipe"
            self.assertEqual(path.lstat().st_mode, stat.S_IFIFO | 0o600)
            fd = os.open(path, os.O_WRONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
            with os.fdopen(fd, "wb", buffering=0) as writer:
                self.assertEqual(writer.write(self.frame), len(self.frame))
            self.feed.write(self.answer)
        return len(wire)

    def decode(self, argv, *, cwd, input, stdout, stderr, timeout, env):
        self.assertEqual((argv, cwd), ([self.reader], self.work))
        self.assertEqual((stdout, stderr, timeout), (subprocess.PIPE, subprocess.DEVNULL, 15))
        self.assertEqual(env, {"PATH": os.defpath, "TMPDIR": str(self.work)})
        self.assertEqual(list(cwd.iterdir()), [])
        self.assertEqual(input, PNG)
        self.frames.append(input)
        return SimpleNamespace(returncode=0, stdout=GUEST)

    def cli(self, reader=None):
        with redirect_stdout(self.out), redirect_stderr(self.err):
            return app.main([str(self.root), str(self.pack), DIGEST, str(reader or self.reader)])

    def failed(self, reader=None):
        with self.assertRaises(SystemExit) as exc:
            self.cli(reader)
        self.assertNotEqual(exc.exception.code, 0)
        self.assertNotIn("mm1.", str(exc.exception))
        self.assertNotIn(str(self.root), str(exc.exception))

    def cleaned(self):
        self.assertFalse(self.work.exists())
        self.channel.close.assert_called_once_with()
        self.pair.__exit__.assert_called_once()
        self.child.wait.assert_called()
        self.child.stdin.close.assert_called_once_with()
        self.assertTrue(self.child.stdout.closed)
        if self.send.called:
            self.assertTrue(self.send.call_args.args[1].closed)

    def test_compact_explicitly_skips_pack_and_upload(self):
        self.compact = True
        with redirect_stdout(self.out), redirect_stderr(self.err):
            self.assertEqual(app.main(["--compact", str(self.root), str(self.reader)]), 0)
        self.allow_display = True
        self.ports.assert_not_called()
        self.send.assert_not_called()
        self.session.share.assert_called_once_with(GUEST)
        self.assertEqual(self.commands, ["qmp_capabilities", "screendump"])
        self.assertNotIn("Apps mounted", self.out.getvalue())
        self.cleaned()

    def test_partial_or_conflicting_pack_arguments_fail_before_launch(self):
        root, reader, pack = map(str, (self.root, self.reader, self.pack))
        for argv in ([root, reader], [root, pack, reader], ["--compact", root, pack, reader],
                     ["--compact", root, pack, DIGEST, reader]):
            with self.subTest(argv=argv), redirect_stderr(self.err), self.assertRaises(SystemExit):
                app.main(argv)
        with self.assertRaises(ValueError):
            with app.running(self.root, self.pack, None):
                self.fail("Accepted a pack without a digest")
        self.popen.assert_not_called()
        self.pair.__enter__.assert_not_called()

    def test_enter_captures_one_frame_and_shows_only_local_invite_in_alternate_screen(self):
        # Fragment both QMP messages and the image, including the final drain after ACK.
        original = os.read

        def fragment(fd, size):
            cap = 3 if fd == self.child.stdout.fileno() else 1
            return original(fd, min(size, cap))

        with patch.object(os, "read", side_effect=fragment):
            self.assertEqual(self.cli(), 0)
        self.allow_display = True
        self.flush.assert_called_once_with(100, app.termios.TCIFLUSH)
        self.assertEqual(self.commands, ["qmp_capabilities", "screendump"])
        self.assertEqual(self.frames, [bytearray()])
        self.session.share.assert_called_once_with(GUEST)
        self.assertEqual(self.input.tell(), 2)
        output = self.out.getvalue()
        self.assertEqual(output.count("mm1."), 1)
        self.assertIn(LOCAL, output.split("\x1b[?1049h")[1].split("\x1b[?1049l")[0])
        self.assertTrue(output.endswith("\x1b[?1049l"))
        self.cleaned()

    def test_interrupt_with_invite_visible_restores_screen_and_closes_link(self):
        readline = self.input.readline

        def interrupt():
            if self.input.tell():
                raise KeyboardInterrupt
            return readline()

        self.input.readline = interrupt
        self.assertEqual(self.cli(), 130)
        self.allow_display = True
        self.assertIn(LOCAL, self.out.getvalue())
        self.assertTrue(self.out.getvalue().endswith("\x1b[?1049l"))
        self.cleaned()

    def test_redirected_mixed_background_and_non_mac_terminals_fail_before_launch(self):
        for invalid in (patch.object(self.input, "isatty", return_value=False),
                        patch.object(self.out, "isatty", return_value=False),
                        patch.object(os, "ttyname", side_effect=["tty1", "tty2"]),
                        patch.object(os, "ttyname", side_effect=OSError()),
                        patch.object(os, "tcgetpgrp", return_value=124),
                        patch.object(sys, "platform", "linux")):
            with invalid:
                self.failed()
        self.popen.assert_not_called()
        self.ports.assert_not_called()
        self.pair.__enter__.assert_not_called()

    def test_reader_must_be_private_executable_with_one_link(self):
        alias = self.root / "alias"
        alias.symlink_to(self.reader)
        self.failed(alias)
        self.failed(self.root)
        self.failed(self.root / "missing")
        with patch.object(os, "getuid", return_value=os.getuid() + 1):
            self.failed()
        for mode in (0o600, 0o711, 0o755):
            self.reader.chmod(mode)
            self.failed()
        self.reader.chmod(0o700)
        os.link(self.reader, self.root / "other")
        self.failed()
        self.popen.assert_not_called()
        self.read_qr.assert_not_called()

    def test_recheck_reader_after_launch_before_feeding_frame(self):
        self.send.side_effect = lambda *a, **kw: self.reader.chmod(0o755)
        self.failed()
        self.read_qr.assert_not_called()
        self.session.share.assert_not_called()
        self.cleaned()

    def test_quit_without_capture_closes_link(self):
        self.input.write("q\n")
        self.input.seek(0)
        self.assertEqual(self.cli(), 0)
        self.assertEqual(self.commands, ["qmp_capabilities"])
        self.read_qr.assert_not_called()
        self.session.share.assert_not_called()
        self.cleaned()

    def test_terminal_lost_on_enter_prevents_capture(self):
        def lost():
            self.foreground.return_value = 0
            return "\n"

        self.input.readline = lost
        self.assertEqual(self.cli(), 0)
        self.assertEqual(self.commands, ["qmp_capabilities"])
        self.read_qr.assert_not_called()
        self.cleaned()

    def test_terminal_lost_during_decode_suppresses_invite(self):
        def lost(*args, **kwargs):
            self.foreground.return_value = 0
            return self.decode(*args, **kwargs)

        self.read_qr.side_effect = lost
        self.assertEqual(self.cli(), 0)
        self.assertEqual(self.frames, [bytearray()])
        self.session.share.assert_not_called()
        self.cleaned()

    def test_unreadable_frame_needs_fresh_enter(self):
        self.input.write("\nq\n")
        self.input.seek(0)
        self.read_qr.side_effect = [SimpleNamespace(returncode=1, stdout=GUEST)]
        self.assertEqual(self.cli(), 0)
        self.assertEqual(self.flush.call_count, 2)
        self.read_qr.assert_called_once()
        self.session.share.assert_not_called()
        self.cleaned()

    def test_corrupt_reader_output_refused_even_on_zero_exit(self):
        self.read_qr.side_effect = [SimpleNamespace(returncode=0, stdout=GUEST + b"\n")]
        self.failed()
        self.session.share.assert_not_called()
        self.assertEqual(self.read_qr.call_args.kwargs["input"], bytearray())
        self.cleaned()

    def test_reader_timeout_wipes_frame_and_closes_link(self):
        self.read_qr.side_effect = subprocess.TimeoutExpired(GUEST.decode(), 15)
        self.failed()
        self.session.share.assert_not_called()
        self.assertEqual(self.read_qr.call_args.kwargs["input"], bytearray())
        self.cleaned()

    def test_partial_greeting_timeout_prevents_upload(self):
        self.greeting = b'{"QMP":'
        self.failed()
        self.send.assert_not_called()
        self.child.terminate.assert_called_once()
        self.cleaned()

    def test_partial_command_write_prevents_upload(self):
        self.child.stdin.write.side_effect = lambda wire: len(wire) - 1
        self.failed()
        self.send.assert_not_called()
        self.cleaned()

    def test_upload_failure_terminates_child_and_link(self):
        self.send.side_effect = RuntimeError(GUEST.decode())
        self.failed()
        self.child.terminate.assert_called_once()
        self.read_qr.assert_not_called()
        self.cleaned()

    def test_link_ends_during_upload(self):
        self.send.side_effect = lambda *a, **kw: self.session.done.set()
        self.failed()
        self.flush.assert_not_called()
        self.cleaned()

    def test_share_error_never_prints_its_invite(self):
        self.session.share.side_effect = RuntimeError(LOCAL)
        self.failed()
        self.assertEqual(self.frames, [bytearray()])
        self.cleaned()

    def test_refuse_preexisting_capture_path(self):
        self.send.side_effect = lambda *a, **kw: (self.work / "frame.pipe").symlink_to(self.reader)
        self.failed()
        self.assertEqual(self.commands, ["qmp_capabilities"])
        self.read_qr.assert_not_called()
        self.cleaned()

    def test_partial_screendump_response_times_out_without_decode(self):
        self.answer = EVENT + b'{"return":{}}'
        self.failed()
        self.read_qr.assert_not_called()
        self.cleaned()

    def test_qmp_error_discards_even_a_complete_frame(self):
        self.answer = b'{"error":{"desc":"' + GUEST + b'"}}\r\n'
        self.failed()
        self.read_qr.assert_not_called()
        self.cleaned()

    def test_frame_size_bounded_before_decode(self):
        with patch.object(app, "LIMIT", len(PNG) - 1):
            self.failed()
        self.read_qr.assert_not_called()
        self.cleaned()

    def test_invalid_frame_signature_never_reaches_reader(self):
        self.frame = b"invalid"
        self.failed()
        self.read_qr.assert_not_called()
        self.cleaned()


if __name__ == "__main__":
    unittest.main()
