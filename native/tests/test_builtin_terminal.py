# SPDX-License-Identifier: GPL-2.0-only
"""Local PTY tests using only synthetic input and an empty disposable HOME."""
import errno
import os
from pathlib import Path
import runpy
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, call, patch


app = runpy.run_path(str(Path(__file__).resolve().parents[1] / "compact/apps/terminal.py"))
Shell = app["Shell"]
Transcript = app["Transcript"]
line = app["line"]
namespace = Shell.__init__.__globals__


class LineMode(unittest.TestCase):
    def test_one_utf8_line(self):
        self.assertEqual(line(""), b"\n")
        self.assertEqual(line("printf 'សួស្តី'"), "printf 'សួស្តី'\n".encode())
        self.assertEqual(line("é" * 1024), b"\xc3\xa9" * 1024 + b"\n")
        for bad in ("ls\npwd", "ls\r", "a\x03", "\t", "\0", "\x1b", "\x7f",
                    "\x9b", "\u2028", "\u2029", "é" * 1025):
            with self.subTest(bad=bad[:5]), self.assertRaises(ValueError):
                line(bad)

    def test_stream(self):
        transcript = Transcript()
        raw = ("A\r\n\x1b[92mខ្មែរ\x1b[0m\rB\tC\0"
               "\x1b]0;title\aD\x1b]52;c;drop\x1b\\E").encode() + b"\xff\xc3"
        for byte in raw:
            transcript.feed(bytes([byte]))
        transcript.feed(b"", final=True)
        self.assertEqual(transcript.text, "A\nខ្មែរ\nB\tCDE��")

    def test_scrollback_deltas_match_retained_text(self):
        transcript = Transcript()
        visible = ""
        for chunk in [b"first", b"a" * 20000, b"b", b"\nx" * 5000, "✓".encode()]:
            drop, added = transcript.feed(chunk)
            self.assertLessEqual(drop, len(visible))
            visible = visible[drop:] + added
            self.assertEqual(visible, transcript.text)
            self.assertLessEqual(len(visible), app["MAX_CHARS"])
            self.assertLessEqual(len(visible.split("\n")), app["MAX_LINES"])
        self.assertEqual(visible, "\n".join(["x"] * 300) + "✓")


class ShellIO(unittest.TestCase):
    def setUp(self):
        self.os = Mock()
        self.os.openpty.return_value = (10, 11)
        for name in ("getuid", "geteuid", "getgid", "getegid"):
            getattr(self.os, name).return_value = 1000
        self.launch = Mock()
        self.enterContext(patch.dict(namespace, os=self.os, termios=Mock(),
                                     subprocess=Mock(Popen=self.launch)))

    def test_only_handset(self):
        for name in ("getuid", "geteuid", "getgid", "getegid"):
            for uid in (0, 1001):
                getattr(self.os, name).return_value = uid
                with self.assertRaises(PermissionError):
                    Shell()
            getattr(self.os, name).return_value = 1000
        self.os.openpty.assert_not_called()
        self.launch.assert_not_called()

    def test_private_interactive_session(self):
        shell = Shell()
        args, options = self.launch.call_args
        self.assertEqual(args[0], ["/usr/bin/setpriv", "--no-new-privs", "--",
                                   "/usr/bin/setsid", "--ctty", "--",
                                   "/usr/bin/bash", "--noprofile", "--norc", "--noediting", "-i"])
        self.assertEqual(options["cwd"], "/home/handset")
        self.assertEqual(options["umask"], 0o077)
        self.assertTrue(options["close_fds"])
        self.assertEqual([options[k] for k in ("stdin", "stdout", "stderr")], [11] * 3)
        env = options["env"]
        self.assertEqual((env["HISTFILE"], env["HISTSIZE"]), ("/dev/null", "0"))
        self.assertEqual(env["TERM"], "dumb")
        self.assertFalse({"BASH_ENV", "ENV", "DISPLAY", "SSH_AUTH_SOCK"} & env.keys())
        self.os.set_blocking.assert_called_once_with(10, False)
        self.os.close.assert_called_once_with(11)
        shell.close()

    def test_startup_failure_closes_both_ends(self):
        self.launch.side_effect = OSError
        with self.assertRaises(OSError):
            Shell()
        self.assertEqual(self.os.close.call_args_list, [call(10), call(11)])

    def test_backpressure_interrupt_and_hangup(self):
        shell = Shell()
        shell.proc.poll.return_value = None
        self.os.write.side_effect = [2, BlockingIOError, 1]
        self.os.read.side_effect = [BlockingIOError, b"progress", OSError(errno.EIO, "ended")]
        shell.queue(line("pwd"))
        self.assertEqual(shell.poll(), b"")
        self.assertEqual(shell.pending, b"d\n")
        with self.assertRaises(ValueError):
            shell.queue(line("ls"))
        self.assertEqual(shell.poll(), b"progress")
        shell.queue(b"\x03")
        self.assertIsNone(shell.poll())
        self.assertEqual(self.os.write.call_args_list,
                         [call(10, b"pwd\n"), call(10, b"d\n"), call(10, b"\x03")])
        self.assertEqual(shell.pending, b"")

    def test_exited_shell_does_not_wait_for_background_output(self):
        shell = Shell()
        shell.proc.poll.return_value = 0
        self.os.read.return_value = b"x" * 4096
        shell.queue(line("pwd"))
        for _ in range(4):
            self.assertEqual(len(shell.poll()), 4096)
        self.assertIsNone(shell.poll())
        self.os.write.assert_not_called()
        shell.close()
        shell.proc.send_signal.assert_not_called()

    def test_eof_and_read_failure(self):
        shell = Shell()
        shell.proc.poll.return_value = None
        self.os.read.side_effect = [OSError(errno.EBADF, "bad fd"), b""]
        with self.assertRaises(OSError):
            shell.poll()
        self.assertIsNone(shell.poll())

    def test_shutdown_signals_only_own_foreground_job(self):
        for job, session, kill in [(0, 123, False), (123, 123, False),
                                   (456, 789, False), (456, 123, True)]:
            self.os.reset_mock()
            shell = Shell()
            shell.proc.pid = 123
            shell.proc.poll.side_effect = [None, 0]
            self.os.tcgetpgrp.return_value = job
            self.os.getsid.return_value = session
            shell.close()
            shell.close()
            self.assertEqual(self.os.close.call_args_list, [call(11), call(10)])
            if kill:
                self.os.killpg.assert_called_once_with(456, signal.SIGKILL)
            else:
                self.os.killpg.assert_not_called()
            shell.proc.send_signal.assert_called_with(signal.SIGHUP)

    def test_shell_that_ignores_hangup_is_reaped(self):
        proc = Mock()
        proc.wait.side_effect = [subprocess.TimeoutExpired("bash", 0.4), -9]
        with patch.dict(namespace, subprocess=subprocess):
            app["reap"](proc)
        proc.kill.assert_called_once_with()
        self.assertEqual(proc.wait.call_count, 2)


@unittest.skipUnless(min(os.getuid(), os.geteuid(), os.getgid(), os.getegid()) > 0
                     and Path("/bin/bash").is_file(), "requires unprivileged local Bash")
class LocalSession(unittest.TestCase):
    def setUp(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (home / "work").mkdir()
        prefix = app["PREFIX"]
        # macOS has no util-linux. Acquire the same private controlling PTY
        # in a fresh, isolated child without changing any real credentials.
        if not all(Path(p).is_file() for p in prefix if p.startswith("/")):
            prefix = (sys.executable, "-IBS", "-c",
                      "import fcntl, os, sys, termios\n"
                      "os.setsid()\n"
                      "fcntl.ioctl(0, termios.TIOCSCTTY, 0)\n"
                      "os.execv(sys.argv[1], sys.argv[1:])")
        account = (os.getuid(), os.geteuid(), os.getgid(), os.getegid())
        self.enterContext(patch.dict(namespace, ACCOUNT=account, HOME=str(home),
                                     BASH="/bin/bash", PREFIX=prefix))
        self.shell = Shell()
        self.addCleanup(self.shell.close)
        self.until(b"$ ")

    def until(self, token):
        data = b""
        end = time.monotonic() + 4
        while time.monotonic() < end:
            chunk = self.shell.poll()
            if chunk is None:
                break
            data = (data + chunk)[-4096:]
            if token in data:
                return
            time.sleep(0.01)
        self.fail("Synthetic shell did not reach the expected state")

    def test_state_input_interrupt_and_exit(self):
        self.shell.queue(line("cd work && name=local"))
        self.until(b"work $ ")
        self.shell.queue(line("printf '<%s>\\n' \"$name\""))
        self.until(b"<local>")
        self.shell.queue(line("printf 'w%s\\n' ait; read value"))
        self.until(b"wait\r\n")
        self.shell.queue(b"\x03")
        self.until(b"work $ ")
        self.shell.queue(line("exit 7"))
        self.shell.poll()
        self.assertEqual(self.shell.proc.wait(timeout=3), 7)
        self.assertFalse((Path(namespace["HOME"]) / ".bash_history").exists())


if __name__ == "__main__":
    unittest.main()
