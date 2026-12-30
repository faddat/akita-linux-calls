# SPDX-License-Identifier: GPL-2.0-only
"""Synthetic accessibility trees and a private in-memory transport. No desktop or network."""
import base64
from contextlib import ExitStack, redirect_stderr, redirect_stdout
import io
from pathlib import Path
import shlex
import subprocess
import sys
import unittest
from unittest.mock import MagicMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from apps import chat_check, copy_invite, invite_guest


class Node:
    def __init__(self, name, role="label", *children):
        self.name, self.role, self.children = name, role, list(children)
        self.value = ""
        self.writes = 0

    def get_name(self):
        return self.name

    def get_role_name(self):
        return self.role

    def get_child_count(self):
        return len(self.children)

    def get_child_at_index(self, i):
        return self.children[i]

    def get_character_count(self):
        return len(self.value)

    def get_text(self, start, end):
        return self.value

    def set_text_contents(self, data):
        self.writes += 1
        self.value = data
        return True


class Phone:
    def __init__(self, number, key=None):
        key = key or bytes([number] * 32)
        self.identity = key.hex()
        port = 52000 + number
        raw = key + bytes((10, 77, 0, number)) + port.to_bytes(2, "big") + b"T" * 16
        self.invite = "mm1." + base64.urlsafe_b64encode(raw).decode()
        self.entry = Node("Friend’s invite", "text")
        self.mode = Node("Local network")
        self.sharing = Node(f"Sharing on 10.77.0.{number}:{port}")
        self.display_id = Node("\n".join(self.identity[i:i+16] for i in range(0, 64, 16)))
        self.token = Node(self.invite)
        self.app = Node("app.py", "application",
                        self.mode, self.sharing, Node("Your ID"), self.display_id, Node("Your invite"),
                        self.token, Node("Friend’s invite"), self.entry, Node("Connect", "push button"))
        self.desktop = Node("desktop", "desktop", self.app, Node("unrelated", "application"))


class TransferTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.output = stack.enter_context(redirect_stdout(io.StringIO()))
        stack.enter_context(redirect_stderr(self.output))
        self.check = stack.enter_context(patch.object(invite_guest, "check_process"))
        self.first, self.second = Phone(1), Phone(2)
        self.requests = []

    def ssh(self, name, args, *, input, timeout):
        self.requests.append((name, args, input))
        number, phone = {"one": (1, self.first), "two": (2, self.second)}[name]
        data = invite_guest.transfer(phone.desktop, number, input.decode("ascii"))
        return subprocess.CompletedProcess([], 0, data.encode("ascii"))

    def tearDown(self):
        for phone in (self.first, self.second):
            self.assertNotIn(phone.invite, self.output.getvalue())
            self.assertNotIn(phone.identity, self.output.getvalue())
        self.assertEqual(self.first.entry.writes, 0)

    def test_single_fill_over_authenticated_pipes(self):
        self.assertTrue(copy_invite.transfer(self.ssh))
        self.assertEqual(self.output.getvalue(), "")
        self.assertEqual(self.second.entry.value, self.first.invite)
        self.assertEqual(self.second.entry.writes, 1)
        self.assertEqual([c.args[0] for c in self.check.call_args_list],
                         [self.first.app, self.second.app, self.second.app])
        self.assertEqual([(name, data) for name, _, data in self.requests],
                         [("one", b""), ("two", self.first.invite.encode())])
        for number, (_, args, _) in enumerate(self.requests, 1):
            command, = args
            self.assertIn(f"id={number}\nother={3-number}\n", command)
            self.assertIn(chat_check.GUARD, command)
            self.assertIn("runuser -u handset", command)
            self.assertIn("akita.panel=portrait", command)
            self.assertNotIn(self.first.invite, command)
            self.assertNotIn(self.second.invite, command)
            self.assertNotIn("do_action", command)
            self.assertNotIn("Gtk.Clipboard", command)
            self.assertEqual(shlex.split(command)[-2:], [str(number), "check_lan"])
        self.assertFalse(copy_invite.transfer(self.ssh))
        self.assertEqual(self.second.entry.writes, 1)

    def test_refuse_nonempty_or_ambiguous_field(self):
        for text in (" ", "typed by the tester", self.first.invite):
            self.second.entry.value = text
            self.assertFalse(copy_invite.transfer(self.ssh))
            self.assertEqual(self.second.entry.value, text)
        self.second.entry.value = ""
        self.second.app.children.append(Node("Friend’s invite", "entry"))
        self.assertFalse(copy_invite.transfer(self.ssh))
        self.assertEqual(self.second.entry.writes, 0)

    def test_refuse_wrong_app_mode_invite_and_identity(self):
        for node, bad in ((self.first.app, "other.py"), (self.second.mode, "Internet relay"),
                          (self.first.token, self.second.invite), (self.second.token, self.first.invite),
                          (self.first.token, "mmr1." + "A" * 72), (self.second.sharing, "Sharing on 10.77.0.2:8"),
                          (self.second.display_id, self.first.identity)):
            original, node.name = node.name, bad
            self.assertFalse(copy_invite.transfer(self.ssh))
            self.assertEqual(self.second.entry.writes, 0)
            node.name = original
        self.second = Phone(2, bytes.fromhex(self.first.identity))
        self.assertFalse(copy_invite.transfer(self.ssh))
        self.assertEqual(self.second.entry.writes, 0)

    def test_unverified_process_or_bad_transport_never_fills(self):
        self.check.side_effect = [None, None, PermissionError("sensitive path")]
        self.assertFalse(copy_invite.transfer(self.ssh))
        self.assertEqual(self.second.entry.writes, 0)
        for reply in (subprocess.CompletedProcess([], 0, self.second.invite.encode()),
                      subprocess.CompletedProcess([], 0, b"unexpected label"),
                      subprocess.CompletedProcess([], 1, b"", b"sensitive path"),
                      subprocess.TimeoutExpired("sensitive path", 10)):
            ssh = Mock(side_effect=[reply])
            self.assertFalse(copy_invite.transfer(ssh))
            ssh.assert_called_once()
        self.assertEqual(self.output.getvalue(), "")

    def test_prompt_retries_and_skips_without_automatic_actions(self):
        with patch.object(copy_invite.sys, "stdin") as tty, patch.object(copy_invite, "transfer") as send:
            tty.isatty.return_value = True
            tty.readline.side_effect = ["s\n", "", "\n", "other\n", "\n"]
            copy_invite.prompt(self.ssh)
            copy_invite.prompt(self.ssh)
            send.assert_not_called()
            send.side_effect = [False, True]
            copy_invite.prompt(self.ssh)
            self.assertEqual(send.call_count, 2)
            self.assertIn("Start sharing", self.output.getvalue())
            self.assertIn("Compare both full IDs", self.output.getvalue())
            tty.isatty.return_value = False
            copy_invite.prompt(self.ssh)
            self.assertEqual(send.call_count, 2)

    def test_window_close_unblocks_prompt(self):
        stopped = Mock()
        stopped.poll.return_value = 0
        with patch.object(copy_invite.sys, "stdin") as tty, patch.object(copy_invite, "transfer") as send, \
                patch.object(copy_invite.select, "select", return_value=([], [], [])):
            tty.isatty.return_value = True
            copy_invite.prompt(self.ssh, [stopped])
            tty.readline.assert_not_called()
            send.assert_not_called()


class ProcessTests(unittest.TestCase):
    def test_only_handset_running_the_installed_launcher(self):
        app = Mock()
        app.get_process_id.return_value = 347
        process, exe, cmdline = MagicMock(), MagicMock(), Mock()
        process.__truediv__.side_effect = {"exe": exe, "cmdline": cmdline}.__getitem__
        process.stat.return_value.st_uid = 1000
        exe.samefile.return_value = True
        correct = b"/usr/bin/python3\0-I\0-B\0/usr/local/lib/akita/mm-chat/app.py\0"
        with patch.object(invite_guest, "Path") as path, patch.object(invite_guest.os, "geteuid", return_value=1000):
            path.return_value.__truediv__.return_value = process
            cmdline.read_bytes.return_value = correct
            invite_guest.check_process(app)
            path.assert_called_once_with("/proc")
            path.return_value.__truediv__.assert_called_once_with("347")
            for bad in (correct.replace(b"/usr/local", b"/tmp"), correct + b"--loopback\0"):
                cmdline.read_bytes.return_value = bad
                with self.assertRaises(ValueError):
                    invite_guest.check_process(app)
            cmdline.read_bytes.return_value = correct
            exe.samefile.return_value = False
            with self.assertRaises(ValueError):
                invite_guest.check_process(app)
            exe.samefile.return_value = True
            process.stat.return_value.st_uid = 0
            with self.assertRaises(ValueError):
                invite_guest.check_process(app)


if __name__ == "__main__":
    unittest.main()
