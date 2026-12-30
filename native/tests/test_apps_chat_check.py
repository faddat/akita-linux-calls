# SPDX-License-Identifier: GPL-2.0-only
"""Drive the real chat event parser with in-memory peers. No SSH, QEMU or sockets."""
import base64
from contextlib import ExitStack, redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import shlex
import signal
import subprocess
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from apps import chat_check


class Process:
    def __init__(self, index, pair):
        self.index, self.pair = index, pair
        self.ip = f"10.77.0.{index}"
        self.key = bytes([index]) * 32
        self.destination = bytes([10, 77, 0, index]) + (7788).to_bytes(2, "big")
        self.status = None
        self.connected = False
        self.commands = []
        self.stdin, self.stdout = Mock(), Mock()
        self.stdin.write.side_effect = self.write
        self.stdout.events = []
        self.stdout.readline.side_effect = lambda limit: self.stdout.events.pop(0)[:limit]
        self.stdout.read.return_value = b""
        self.receipt_delta = 0
        self.ready = {}

    def poll(self):
        return self.status

    def kill(self):
        self.status = -9

    def wait(self, timeout):
        return self.status

    def emit(self, kind, **fields):
        data = json.dumps(dict(type=kind, **fields), ensure_ascii=False).encode()
        self.stdout.events.append(data + b"\n")

    def write(self, data):
        command = json.loads(data)
        self.commands.append(command)
        other = self.pair[2 - self.index]
        kind = command["type"]
        if kind == "start":
            raw = self.key + self.destination + b"T" * 16
            self.invite = "mm1." + base64.urlsafe_b64encode(raw).decode()
            fields = dict(id=self.key.hex(), invite=self.invite, addr=f"{self.ip}:7788")
            fields.update(self.ready)
            self.emit("ready", **fields)
        elif kind == "connect" and command["invite"] == other.invite:
            self.emit("connecting", peer=other.key.hex())
            other.emit("incoming", peer=self.key.hex())
        elif kind in ("decline", "disconnect"):
            self.connected = other.connected = False
            for p in self.pair:
                p.emit("disconnected", reason="declined" if kind == "decline" else "ended")
        elif kind == "accept" and command["peer"] == other.key.hex():
            self.connected = other.connected = True
            self.emit("connected", peer=other.key.hex())
            other.emit("connected", peer=self.key.hex())
        elif kind == "send" and not self.connected:
            self.emit("error", code="not_connected")
        elif kind == "send":
            self.emit("delivered", tag=command["tag"] + self.receipt_delta)
            other.emit("message", text=command["text"], peer=self.key.hex(), tag=command["tag"])
        elif kind == "stop":
            self.emit("stopped")
            self.status = 0
        else:
            raise AssertionError("unexpected command or rewritten invite")
        return len(data)


class ChatCheckTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.pair = []
        self.pair.extend(Process(i, self.pair) for i in (1, 2))
        self.spawn = stack.enter_context(patch.object(subprocess, "Popen", side_effect=self.pair))
        self.output = stack.enter_context(redirect_stdout(io.StringIO()))
        stack.enter_context(redirect_stderr(self.output))

        def available(reads, writes, errors, timeout):
            return [s for s in reads if s.events], [], []

        stack.enter_context(patch.object(chat_check.peers.select, "select", side_effect=available))
        self.alarm_handler = signal.getsignal(signal.SIGALRM)

    def tearDown(self):
        self.assertEqual(signal.getsignal(signal.SIGALRM), self.alarm_handler)
        for proc in self.pair:
            for secret in (proc.key.hex(), "mm1.", "សួស្តី", "pending", "🌏", "chat-check-"):
                self.assertNotIn(secret, self.output.getvalue())

    def test_direct_pair(self):
        chat_check.run()
        self.assertIn("Direct LAN chat passed", self.output.getvalue())
        self.assertEqual(self.spawn.call_count, 2)
        for proc, name, call in zip(self.pair, ("one", "two"), self.spawn.call_args_list):
            argv = call.args[0]
            self.assertEqual(argv[:-1], ["ssh", "-F", "ssh_config", "-T", f"akita-{name}"])
            self.assertEqual(call.kwargs["stderr"], subprocess.DEVNULL)
            remote = argv[-1]
            for check in ("linux,dummy-virt", "akita.lab=virt", "akita.peer=$id", "virt eth0 10.0.2.15",
                          "ip -4 route show default", "ip -6 route show default", "dev eth1",
                          "test -z \"$v4$v6\"", "runuser -u handset", "check_lan"):
                self.assertIn(check, remote)
            self.assertEqual(remote.splitlines().count("check_lan"), 2)
            self.assertNotIn("127.0.0.1", remote)
            self.assertNotIn(proc.key.hex(), remote)
            first = proc.commands[0]
            self.assertEqual((first["type"], first["bind"], first["port"]), ("start", proc.ip, 7788))
            self.assertRegex(first["dir"], r"^/run/user/1000/chat-check-[0-9a-f]{16}$")
            self.assertIn(first["dir"], shlex.split(remote))
            types = [c["type"] for c in proc.commands]
            self.assertEqual(types.count("decline"), 1)
            self.assertEqual(types.count("accept"), 1)
            self.assertEqual(types.count("connect"), 2)
            messages = [c["text"] for c in proc.commands if c["type"] == "send"]
            self.assertEqual(messages.count("pending"), 2)
            self.assertEqual(sum(len(s.encode()) == 4096 for s in messages), 2)
            self.assertEqual(sum(not s.isascii() and len(s.encode()) < 4096 for s in messages), 2)
            self.assertEqual(types[-1], "stop")
            self.assertEqual(proc.status, 0)
            proc.stdin.close.assert_called_once()
            proc.stdout.close.assert_called_once()

    def test_changed_destination_aborts_before_connect(self):
        self.pair[1].destination = bytes([127, 0, 0, 1]) + (7788).to_bytes(2, "big")
        with self.assertRaisesRegex(RuntimeError, "startup"):
            chat_check.run()
        for proc in self.pair:
            self.assertEqual([c["type"] for c in proc.commands], ["start"])
            self.assertEqual(proc.status, -9)

    def test_wrong_port_is_rejected_even_when_ready_addr_is_correct(self):
        self.pair[0].destination = bytes([10, 77, 0, 1]) + (7789).to_bytes(2, "big")
        with self.assertRaisesRegex(RuntimeError, "startup"):
            chat_check.run()
        self.spawn.assert_called_once()

    def test_mismatched_identity(self):
        self.pair[0].ready["id"] = "aa" * 32
        with self.assertRaisesRegex(RuntimeError, "startup"):
            chat_check.run()
        self.spawn.assert_called_once()

    def test_receipt_must_match(self):
        self.pair[1].receipt_delta = 1
        with self.assertRaisesRegex(RuntimeError, "delivery"):
            chat_check.run()
        self.assertTrue(all(proc.status == -9 for proc in self.pair))

    def test_private_error_data_suppressed(self):
        self.pair[0].stdin.write.side_effect = ValueError("sensitive guest text")
        with self.assertRaisesRegex(RuntimeError, "startup") as caught:
            chat_check.run()
        self.assertNotIn("sensitive", self.output.getvalue() + str(caught.exception))


if __name__ == "__main__":
    unittest.main()
