# SPDX-License-Identifier: GPL-2.0-only
"""One local UDP client, synthetic procfs and anonymous pipes. No SSH, VM or external network."""
import base64
from contextlib import ExitStack, contextmanager, redirect_stderr, redirect_stdout
import io
import os
from pathlib import Path
import select
import shlex
import socket
import subprocess
import sys
import threading
import unittest
from unittest.mock import MagicMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from apps import host_chat, host_chat_guest as guest, invite_guest


def fixture(ip=(10, 77, 0, 1), port=53123, token=b"T"):
    raw = b"K" * 32 + bytes(ip) + port.to_bytes(2, "big") + token * 16
    return "mm1." + base64.urlsafe_b64encode(raw).decode()


def frame(data):
    return len(data).to_bytes(2, "big") + data


def read_exact(fd, count):
    data = b""
    while len(data) < count:
        if not select.select([fd], [], [], 2)[0]:
            raise AssertionError("timed out awaiting fixture datagram")
        chunk = os.read(fd, count - len(data))
        if not chunk:
            raise AssertionError("unexpected pipe closure")
        data += chunk
    return data


class HostSessionTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.output = stack.enter_context(redirect_stdout(io.StringIO()))
        stack.enter_context(redirect_stderr(self.output))
        self.phone = Mock()
        self.phone.poll.return_value = None
        self.ssh = Mock(return_value=subprocess.CompletedProcess([], 0, fixture().encode(), b""))
        self.process = Mock()
        self.process.poll.return_value = None
        self.receive, send = os.pipe()
        receive, self.reply = os.pipe()
        stack.callback(os.close, self.receive)
        stack.callback(os.close, self.reply)
        self.process.stdin = stack.enter_context(os.fdopen(send, "wb", buffering=0))
        self.process.stdout = stack.enter_context(os.fdopen(receive, "rb", buffering=0))
        self.spawn = stack.enter_context(patch.object(subprocess, "Popen", return_value=self.process))
        self.done = threading.Event()

    def tearDown(self):
        self.assertEqual(self.output.getvalue(), "")

    def client(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.addCleanup(sock.close)
        sock.bind(("127.0.0.1", 0))
        sock.settimeout(2)
        return sock

    def test_real_loopback_with_fragmented_and_combined_anonymous_pipe_frames(self):
        os.write(self.reply, fixture().encode())
        with host_chat.session(self.ssh, [self.phone], _done=self.done) as invitation:
            self.assertEqual(self.ssh.call_args.args[0], "one")
            self.assertEqual(self.ssh.call_args.kwargs["input"], b"")
            argv = self.spawn.call_args.args[0]
            self.assertEqual(argv[:-1], ["ssh", "-F", "ssh_config", "-T", "akita-one"])
            self.assertEqual(self.spawn.call_args.kwargs["stderr"], subprocess.DEVNULL)
            for command in (self.ssh.call_args.args[1][0], argv[-1]):
                self.assertIn("id=1\nother=2", command)
                self.assertIn("linux,dummy-virt", command)
                self.assertIn("ip -4 route show default", command)
                self.assertIn("ip -6 route show default", command)
                self.assertIn("local 10.77.0.1 dev lo ", command)
                self.assertIn("runuser -u handset", command)
                self.assertNotIn(fixture(), command)
                args = shlex.split(command)
                compile(args[args.index("-c")+1], "<guest>", "exec")
            original = base64.urlsafe_b64decode(fixture()[4:])
            local = base64.urlsafe_b64decode(invitation[4:])
            self.assertEqual(local[:32] + local[38:], original[:32] + original[38:])
            self.assertEqual(local[32:36], b"\x7f\0\0\1")
            target = ("127.0.0.1", int.from_bytes(local[36:38], "big"))
            self.assertGreaterEqual(target[1], 1024)
            a, b = self.client(), self.client()
            data = bytes(range(256)) * 16
            a.sendto(data, target)
            self.assertEqual(read_exact(self.receive, len(data)+2), frame(data))
            b.sendto(b"other sender", target)
            a.sendto(b"again", target)
            self.assertEqual(read_exact(self.receive, 7), frame(b"again"))
            response = frame(b"one") + frame(data) + frame(b"two")
            os.write(self.reply, response[:1])
            self.assertFalse(select.select([a], [], [], 0.03)[0])
            os.write(self.reply, response[1:4])
            self.assertFalse(select.select([a], [], [], 0.03)[0])
            os.write(self.reply, response[4:])
            for expected in (b"one", data, b"two"):
                self.assertEqual(a.recvfrom(65536), (expected, target))
            self.assertFalse(select.select([self.receive], [], [], 0.03)[0])
            self.phone.poll.return_value = 0
            self.assertTrue(self.done.wait(2))
            self.assertTrue(self.process.stdin.closed)
        self.process.wait.assert_called_once()
        self.assertTrue(self.process.stdin.closed and self.process.stdout.closed)

    def test_tampered_handshake_stops_before_host_binding(self):
        os.write(self.reply, fixture(token=b"Z").encode())
        with patch.object(socket, "socket") as create, self.assertRaisesRegex(RuntimeError, "verify"):
            with host_chat.session(self.ssh):
                self.fail("unverified invite")
        create.assert_not_called()
        self.process.wait.assert_called_once()

    def test_disallow_relay_control_second_and_invalid_port(self):
        for bad in ("mmr1." + "a" * 72, fixture(ip=(10, 0, 2, 15)), fixture(ip=(10, 77, 0, 2)),
                    fixture(ip=(127, 0, 0, 1)), fixture(port=0), fixture() + "\n"):
            self.ssh.return_value.stdout = bad.encode()
            with self.assertRaisesRegex(RuntimeError, "verify") as caught:
                with host_chat.session(self.ssh):
                    self.fail("invalid invite")
            self.assertNotIn(bad, str(caught.exception))
        self.spawn.assert_not_called()

    def test_reject_stopped_or_paired_preview(self):
        with self.assertRaises(RuntimeError), host_chat.session(self.ssh, [self.phone, self.phone]):
            self.fail("accepted pair")
        self.phone.poll.return_value = 0
        with self.assertRaises(RuntimeError), host_chat.session(self.ssh, [self.phone]):
            self.fail("accepted stopped phone")
        self.ssh.assert_not_called()

    def test_closed_stream_and_invalid_framing_end_link(self):
        os.write(self.reply, fixture().encode())
        with host_chat.session(self.ssh, _done=self.done):
            os.write(self.reply, b"\xff\xff")
            self.assertTrue(self.done.wait(2))
        self.process.wait.assert_called_once()

    def test_interruption_closes_pipes_and_reaps_child(self):
        os.write(self.reply, fixture().encode())
        self.process.wait.side_effect = [subprocess.TimeoutExpired("synthetic", 2), 0]
        with self.assertRaises(KeyboardInterrupt), host_chat.session(self.ssh, _done=self.done):
            raise KeyboardInterrupt
        self.assertTrue(self.done.is_set())
        self.process.kill.assert_called_once()
        self.assertTrue(self.process.stdin.closed and self.process.stdout.closed)


class GuestSocketTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.proc = MagicMock()
        self.child = MagicMock()
        self.fd = Mock()
        self.child.stat.return_value.st_uid = 1000
        self.proc.glob.return_value = [self.child]
        self.top = {name: Mock() for name in ("sys/net/ipv4/ip_local_port_range", "net/udp")}
        self.proc.__truediv__.side_effect = self.top.__getitem__
        self.top["sys/net/ipv4/ip_local_port_range"].read_text.return_value = "32768 60999"
        self.row = "1: 01004D0A:CF83 00000000:0000 07 0:0 0:0 0 1000 0 8423 2 0\n"
        self.top["net/udp"].read_text.return_value = "header\n" + self.row
        self.files = {name: Mock() for name in ("exe", "cmdline", "status", "fd")}
        self.child.__truediv__.side_effect = self.files.__getitem__
        self.files["exe"].samefile.return_value = True
        self.files["cmdline"].read_bytes.return_value = b"/usr/local/bin/mm-chat\0--stdio\0"
        self.files["status"].read_text.return_value = "Name:\tmm-chat\nPPid:\t721\n"
        self.files["fd"].iterdir.return_value = [self.fd]
        stack.enter_context(patch.object(guest, "Path", return_value=self.proc))
        stack.enter_context(patch.object(guest.os, "geteuid", return_value=1000))
        self.readlink = stack.enter_context(patch.object(guest.os, "readlink", return_value="socket:[8423]"))

    def test_exact_child_bound_to_own_eth1_socket(self):
        self.assertEqual(guest._checked_socket(721, 53123), (self.fd, "socket:[8423]"))
        self.files["exe"].samefile.assert_called_once_with("/usr/local/bin/mm-chat")
        with self.assertRaises(ValueError):
            guest._checked_socket(722, 53123)
        with self.assertRaises(ValueError):
            guest._checked_socket(721, 9090)

    def test_socket_must_match_every_field_and_be_unique(self):
        for row in (self.row * 2, self.row.replace("01004D0A", "02004D0A"),
                    self.row.replace("1000", "0"), self.row.replace("CF83", "CF84"),
                    self.row.replace("00000000:0000", "02004D0A:1234"), self.row.replace("07", "01")):
            self.top["net/udp"].read_text.return_value = "header\n" + row
            with self.assertRaises(ValueError):
                guest._checked_socket(721, 53123)

    def test_uid_executable_argv_and_fd_are_checked(self):
        for item, field, bad in ((self.child.stat.return_value, "st_uid", 0),
                                 (self.files["exe"].samefile, "return_value", False),
                                 (self.files["cmdline"].read_bytes, "return_value", b"mm-chat\0--other\0"),
                                 (self.readlink, "return_value", "socket:[8424]")):
            with patch.object(item, field, bad), self.assertRaises(ValueError):
                guest._checked_socket(721, 53123)

    def test_guest_destination_only_from_the_verified_app(self):
        view = Mock()
        app = Mock()
        app.get_name.return_value = "app.py"
        app.get_process_id.return_value = 721
        view.children.return_value = [app]
        view.transfer.return_value = fixture()
        view.endpoint = invite_guest.endpoint
        buffer = io.BytesIO()
        with patch.dict(sys.modules, {"gi": Mock(), "gi.repository": Mock()}), \
                patch.object(sys, "stdout") as output, patch.object(sys, "stdin") as source, \
                patch.object(guest, "_pump") as pump, patch.object(socket, "socket") as create:
            output.buffer = buffer
            guest.serve(view)
            udp = create.return_value.__enter__.return_value
            udp.bind.assert_called_once_with(("10.77.0.1", 0))
            udp.connect.assert_called_once_with(("10.77.0.1", 53123))
            source.buffer.read.assert_not_called()
            self.assertEqual(buffer.getvalue(), fixture().encode())
            active = pump.call_args.args[-1]
            self.assertTrue(active())
            self.readlink.return_value = "socket:[1234]"
            self.assertFalse(active())


class ConsentTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.output = stack.enter_context(redirect_stdout(io.StringIO()))
        stack.enter_context(redirect_stderr(self.output))
        self.phone = Mock()
        self.phone.poll.return_value = None
        self.ssh = Mock()
        self.start = stack.enter_context(patch.object(host_chat, "session"))
        self.read_enter = host_chat._enter
        self.enter = stack.enter_context(patch.object(host_chat, "_enter"))

    def test_no_automatic_read_or_redirect(self):
        host_chat.prompt(self.ssh, [self.phone])
        self.enter.assert_not_called()
        with patch.object(host_chat, "_terminal", return_value=True):
            self.enter.return_value = False
            host_chat.prompt(self.ssh, [self.phone])
            self.enter.assert_called_once()
        self.start.assert_not_called()
        self.ssh.assert_not_called()

    def test_only_same_foreground_tty(self):
        with patch.object(sys, "stdin") as src, patch.object(sys, "stdout") as dst, \
                patch.object(os, "ttyname") as ttyname, patch.object(os, "getpgrp", return_value=44), \
                patch.object(os, "tcgetpgrp") as active:
            src.isatty.return_value = dst.isatty.return_value = True
            ttyname.side_effect = ["one", "two"]
            self.assertFalse(host_chat._terminal())
            ttyname.side_effect = None
            ttyname.return_value = "one"
            active.return_value = 45
            self.assertFalse(host_chat._terminal())
            active.return_value = 44
            self.assertTrue(host_chat._terminal())
            dst.isatty.return_value = False
            self.assertFalse(host_chat._terminal())

    def test_empty_enter_is_required(self):
        with patch.object(sys, "stdin") as tty, patch.object(host_chat, "_terminal", return_value=True), \
                patch.object(select, "select", return_value=([tty], [], [])):
            tty.readline.side_effect = ["", "s\n", " \n", "extra\n", "\n"]
            self.assertEqual([self.read_enter([self.phone]) for _ in range(5)], [False, False, False, False, True])

    def test_explicit_enter_only_displays_on_temporary_screen(self):
        local = host_chat._local_invite(fixture(), 55123)
        @contextmanager
        def opened(*args, **kwargs):
            self.enter.assert_called_once()
            self.assertNotIn(local, self.output.getvalue())
            yield local
        self.start.side_effect = opened
        self.enter.side_effect = [True, KeyboardInterrupt]
        with patch.object(host_chat, "_terminal", return_value=True), self.assertRaises(KeyboardInterrupt):
            host_chat.prompt(self.ssh, [self.phone])
        output = self.output.getvalue()
        self.assertEqual(output.count(local), 1)
        self.assertLess(output.index("\x1b[?1049h"), output.index(local))
        self.assertTrue(output.endswith("\x1b[?1049l"))
        self.assertNotIn(fixture(), output)

    def test_terminal_change_cancels_before_display(self):
        self.enter.return_value = True
        self.start.return_value.__enter__.return_value = fixture()
        with patch.object(host_chat, "_terminal", side_effect=[True, False]):
            host_chat.prompt(self.ssh, [self.phone])
        self.assertNotIn(fixture(), self.output.getvalue())

    def test_private_failure_never_printed(self):
        self.enter.side_effect = [True, False]
        self.start.side_effect = RuntimeError("sensitive path " + fixture())
        with patch.object(host_chat, "_terminal", return_value=True):
            host_chat.prompt(self.ssh, [self.phone])
        self.assertNotIn("sensitive", self.output.getvalue())
        self.assertNotIn(fixture(), self.output.getvalue())


if __name__ == "__main__":
    unittest.main()
