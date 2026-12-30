# SPDX-License-Identifier: GPL-2.0-only
"""Exercise silent-call stdio in memory, without SSH, sockets, guests or audio."""
import base64
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import shlex
import signal
import subprocess
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1])]
from apps import silent_check as check  # noqa: E402
import test_apps_chat_check as chat  # noqa: E402


class Process(chat.Process):
    """Add the opt-in voice events to the desktop chat fixture."""

    def __init__(self, index, pair):
        super().__init__(index, pair)
        self.port = 7787 + index
        self.destination = bytes([10, 77, 0, index]) + self.port.to_bytes(2, "big")
        self.ready["addr"] = f"{self.ip}:{self.port}"
        self.stdout.fileno.return_value = index
        self.session = index
        self.call = self.seq = 0
        self.muted = False
        self.fault = None

    def state(self, state):
        other = self.pair[2 - self.index]
        self.emit("voice", peer=other.key.hex(), state=state, muted=self.muted,
                  session=f"{self.session:016x}", call=self.call)

    def write(self, data):
        command = json.loads(data)
        kind = command["type"]
        other = self.pair[2 - self.index]
        if not kind.startswith("voice_"):
            if kind == "disconnect":
                other.state("unavailable")
            count = super().write(data)
            if kind == "accept":
                for peer in self.pair:
                    peer.session += 2
                    peer.state("ready")
            return count

        self.commands.append(command)
        if not self.connected or command["session"] != f"{self.session:016x}":
            raise AssertionError
        if kind == "voice_call":
            self.call = other.call = sum(c["type"] == kind for c in self.commands)
            self.state("dialing")
            other.state("ringing")
        elif command["call"] != self.call:
            raise AssertionError
        elif kind == "voice_accept":
            self.state("active")
            other.state("active")
        elif kind == "voice_mute":
            self.muted = command["muted"]
            self.state("active")
        elif kind == "voice_end":
            for peer in self.pair:
                peer.state("ended")
                peer.call = 0
                peer.state("ready")
        elif kind == "voice_frame":
            raw = base64.b64decode(command["data"], validate=True)
            if len(raw) != 640:
                raise AssertionError
            if (not self.muted or self.fault == "leak") and self.fault != "loss":
                payload = command["data"] if self.fault != "corrupt" else "A" * 856
                other.emit("voice_frame", session=f"{other.session:016x}", call=self.call,
                           seq=self.seq, data=payload)
                self.seq += 1
        else:
            raise AssertionError
        return len(data)


class SilentTests(unittest.TestCase):
    def setUp(self):
        self.previous = signal.getsignal(signal.SIGALRM)
        self.output = self.enterContext(redirect_stdout(io.StringIO()))
        self.enterContext(redirect_stderr(self.output))
        self.pair = []
        self.pair.extend(Process(i, self.pair) for i in (1, 2))
        self.spawn = self.enterContext(patch.object(subprocess, "Popen", side_effect=self.pair))
        self.now = 0.0
        self.enterContext(patch.multiple(check.voice, monotonic=lambda: self.now,
                                         select=SimpleNamespace(select=self.available),
                                         os=SimpleNamespace(read=self.read)))

    def available(self, reads, writes, errors, timeout):
        ready = [peer for peer in reads if peer.process.stdout.events]
        if not ready:
            self.now += timeout
        return ready, [], []

    def read(self, fd, limit):
        events = self.pair[fd - 1].stdout.events
        chunk = events.pop(0)
        count = min(limit, 201)
        if len(chunk) > count:
            events.insert(0, chunk[count:])
        return chunk[:count]

    def tearDown(self):
        self.assertEqual(signal.getsignal(signal.SIGALRM), self.previous)
        for proc in self.pair:
            for value in (proc.key.hex(), "mm1.", "សួស្តី", "silent-check-", "sensitive"):
                self.assertNotIn(value, self.output.getvalue())

    def test_private_guards_and_two_way_calls(self):
        check.run()
        self.assertIn("Full desktop silent calls passed", self.output.getvalue())
        self.assertEqual(self.spawn.call_count, 2)
        for proc, name, launch in zip(self.pair, ("one", "two"), self.spawn.call_args_list):
            argv = launch.args[0]
            self.assertEqual(argv[:-1], ["ssh", "-F", "ssh_config", "-T", "akita-" + name])
            self.assertEqual(launch.kwargs["stderr"], subprocess.DEVNULL)
            remote = argv[-1]
            self.assertIn(check.chat_check.GUARD, remote)
            self.assertEqual(remote.splitlines().count("check_lan"), 2)
            self.assertIn("phosh.service", remote)
            self.assertIn("runuser -u handset", remote)
            self.assertNotIn(proc.key.hex(), remote)
            self.assertNotIn("mm1.", remote)
            self.assertNotIn("127.0.0.1", remote)
            start = proc.commands[0]
            path = start["dir"]
            self.assertRegex(path, r"^/run/user/1000/silent-check-[0-9a-f]{16}$")
            self.assertEqual(start, dict(type="start", bind=proc.ip, port=proc.port, dir=path, voice=True))
            parts = shlex.split(remote)
            self.assertEqual(parts[parts.index("-c") + 1:parts.index("-c") + 5],
                             [check.HANDSET, "silent-check", path, proc.ip])
            self.assertIn('test ! -e "' + path + '"', remote)
            self.assertIn('trap \'rm -f "$1/identity" && rmdir "$1"\' EXIT', check.HANDSET)
            self.assertIn('/usr/local/lib/akita/call-preview/full_pair.py', check.HANDSET)
            self.assertEqual(check.HANDSET.count('check_link "$2"'), 2)
            self.assertIn("/usr/local/lib/akita/call-preview/mm-chat --stdio", check.HANDSET)
            types = [command["type"] for command in proc.commands]
            self.assertEqual(types.count("voice_call"), 2)
            self.assertEqual(types.count("voice_accept"), 1)
            self.assertEqual(types.count("voice_end"), 2)
            self.assertEqual(types.count("voice_mute"), 2)
            self.assertEqual(types.count("voice_frame"), 144)
            self.assertEqual(types.count("send"), 8)
            self.assertEqual(types[-1], "stop")
            self.assertEqual(proc.status, 0)
            proc.stdin.close.assert_called_once()
            proc.stdout.close.assert_called_once()

    def test_wrong_lan_or_port_never_connects(self):
        self.pair[1].destination = bytes([10, 77, 0, 1]) + (7788).to_bytes(2, "big")
        with self.assertRaisesRegex(RuntimeError, "startup"):
            check.run()
        for proc in self.pair:
            self.assertEqual([c["type"] for c in proc.commands], ["start"])
            self.assertTrue(proc.stdin.close.called)
            self.assertEqual(proc.status, -9)

    def test_reject_relay(self):
        self.pair[0].ready["relay"] = "sensitive"
        with self.assertRaisesRegex(RuntimeError, "startup"):
            check.run()
        self.spawn.assert_called_once()

    def test_no_private_error_text(self):
        self.pair[0].stdin.write.side_effect = ValueError("sensitive")
        with self.assertRaisesRegex(RuntimeError, "startup") as failure:
            check.run()
        self.assertNotIn("sensitive", str(failure.exception))

    def test_mute_leak(self):
        self.pair[0].fault = "leak"
        with self.assertRaisesRegex(RuntimeError, "mute"):
            check.run()

    def test_corrupt_frame(self):
        self.pair[0].fault = "corrupt"
        with self.assertRaisesRegex(RuntimeError, "two-way media"):
            check.run()

    def test_one_way_loss(self):
        self.pair[1].fault = "loss"
        with self.assertRaisesRegex(RuntimeError, "two-way media"):
            check.run()

    def test_bad_delivery_receipt(self):
        self.pair[1].receipt_delta = 1
        with self.assertRaisesRegex(RuntimeError, "two-way media"):
            check.run()


if __name__ == "__main__":
    unittest.main()
