# SPDX-License-Identifier: GPL-2.0-only
"""Offline checks for the two loopback fixtures. No devices or network interfaces."""
import base64
import importlib.util
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

source = Path(__file__).resolve().parents[1] / "chat/tests/art/apple_art.py"
spec = importlib.util.spec_from_file_location("apple_art", source)
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)


def ticket(address=b"\x7f\0\0\1", port=48888, key=b"B" * 32):
    raw = key + address + port.to_bytes(2, "big") + bytes(16)
    return b"mm1." + base64.urlsafe_b64encode(raw)


class TestArtWire(unittest.TestCase):
    def setUp(self):
        self.peer = SimpleNamespace(id=(b"A" * 32).hex(), port=45555)

    def test_remote_loopback_only(self):
        self.assertEqual(runner.remote(ticket(), self.peer), ((b"B" * 32).hex(), 48888))
        for addr in (bytes(4), b"\x7f\0\0\2", b"\xc0\xa8\1\1", b"\xff" * 4):
            with self.assertRaises(runner.art.Failure):
                runner.remote(ticket(addr), self.peer)

    def test_reject_invalid_endpoints(self):
        for candidate in (ticket()[:-1], ticket() + b"!", b"mm2." + ticket()[4:],
                          ticket()[:11] + b"=" + ticket()[12:], ticket(port=0),
                          ticket(port=1023), ticket(port=self.peer.port), ticket(key=b"A" * 32)):
            with self.assertRaises(runner.art.Failure):
                runner.remote(candidate, self.peer)
        self.peer.port = 443
        with self.assertRaises(runner.art.Failure):
            runner.remote(ticket(), self.peer)

    def test_ready_matches_advertised_destination(self):
        peer = runner.art.Peer.__new__(runner.art.Peer)
        ready = dict(id=(b"B" * 32).hex(), invite=ticket().decode(), addr="127.0.0.1:48888")
        peer.accept_ready(ready)
        self.assertEqual(peer.port, 48888)
        for edit in (dict(addr="127.0.0.1:48889"), dict(id=self.peer.id),
                     dict(relay="example.invalid"), dict(invite=ticket(port=0).decode())):
            with self.assertRaises(runner.art.Failure):
                peer.accept_ready(ready | edit)

    def test_pipes_only_and_truncated_read(self):
        rx, tx = os.pipe()
        self.addCleanup(os.close, rx)
        with os.fdopen(tx, "wb") as pipe, tempfile.TemporaryFile() as regular:
            runner.private_pipes(rx, pipe.fileno())
            for pair in ((rx, regular.fileno()), (regular.fileno(), tx)):
                with self.assertRaises(runner.art.Failure):
                    runner.private_pipes(*pair)
            runner.write(tx, b"abcdef")
            self.assertEqual(runner.read(rx, 4), b"abcd")
        with self.assertRaises(runner.art.Failure):
            runner.read(rx, 3)
