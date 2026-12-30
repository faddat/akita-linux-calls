# SPDX-License-Identifier: GPL-2.0-only
"""No guest, helper processes, sockets, identities, hardware or audio files."""

import base64
from collections import deque
from contextlib import nullcontext
import importlib.util
import math
import os
from pathlib import Path
import runpy
import struct
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


ROOT = Path(__file__).resolve().parents[2]
LINUX = ROOT / "iroh/chat/linux"
spec = importlib.util.spec_from_file_location("iroh_call", ROOT / "audio/headset-lab/iroh_call.py")
lab = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lab)
Chat = runpy.run_path(str(LINUX / "chat.py"))["Chat"]
Voice = runpy.run_path(str(LINUX / "voice_lab.py"))["Voice"]


def tone(hz, rate, count, phase=0.5):
    return struct.pack(f"<{count}h", *(round(8192 * math.sin(phase + math.tau * hz * n / rate))
                                      for n in range(count)))


class Signals(unittest.TestCase):
    def test_both_directions_and_loss(self):
        for target, rate, other in ((430, 16000, 920), (920, 8000, 430)):
            def matches(pcm):
                return lab.directional(pcm, rate, target, other)
            self.assertTrue(matches(tone(target, rate, rate // 2) + bytes(rate)))
            self.assertFalse(matches(tone(other, rate, rate)))
            self.assertFalse(matches(bytes(rate)))
            self.assertFalse(matches(tone(target, rate, rate // 8)))
            self.assertFalse(matches(tone(target, rate, rate // 2) + tone(other, rate, rate // 2)))
            self.assertFalse(matches(bytes(rate + 1)))

    def test_remote_pacing_phase_and_stop(self):
        with patch.object(lab, "monotonic", return_value=0.0) as clock:
            src = lab.Remote()
            src.start()
            frames = bytearray()
            for n in range(5):
                clock.return_value = n * 0.020
                frames.extend(src.capture())
                self.assertIsNone(src.capture())
            self.assertTrue(bytes(frames) == src.wave)
            src.receive(bytes(640))
            src.stop()
            self.assertIsNone(src.capture())
            self.assertFalse(src.take())


class Headset(lab.Remote):
    """In-memory gateway adapter paired with an imaginary 8 kHz headset."""

    def __init__(self, fault):
        super().__init__()
        self.fault = fault
        self.opens = 0
        self.wave = tone(430, 16000, 1600)
        self.transmitted = self.received = 0

    def start(self):
        self.opens += 1
        super().start()

    @property
    def connected(self):
        return self.next is not None or self.fault == f"stuck {self.opens}"

    def check(self):
        pass

    def capture(self):
        # The SCO transport continues while Voice suppresses uplink.
        self.transmitted += 40
        return super().capture()

    def receive(self, frame):
        self.received += 160
        super().receive(struct.pack("<160h", *struct.unpack("<320h", frame)[::2]))


class Endpoint:
    """Route synthetic IPC commands synchronously, preserving the real client logic."""

    def __init__(self, n, fault):
        self.n = n
        self.call = 0
        self.id = f"{n:064x}"
        self.session = f"{n:016x}"
        self.fault = fault
        self.sequence = 0
        self.outbox = Mock()
        self.stopped = False
        self.process = Mock()
        self.process.wait.return_value = 0
        address = b"\x7f\0\0\x01" if fault != "wrong link" else b"\x0a\0\0\x01"
        raw = bytes.fromhex(self.id) + address + n.to_bytes(2, "big") + bytes(16)
        invite = "mm1." + base64.urlsafe_b64encode(raw).decode()
        self.queue = deque([dict(type="ready", addr=f"127.0.0.1:{n}", id=self.id, invite=invite)])

    def stop(self):
        self.stopped = True

    def discard_audio(self):
        pass

    def events(self):
        while self.queue:
            yield self.queue.popleft()

    def state(self, name, muted=False):
        self.queue.append(dict(type="voice", state=name, session=self.session, peer=self.other.id,
                               call=0 if name in ("ready", "unavailable") else self.call, muted=muted))

    def send(self, cmd):
        other = self.other
        match cmd["type"]:
            case "connect":
                self.queue.append(dict(type="connecting", peer=other.id))
                other.queue.append(dict(type="incoming", peer=self.id))
            case "accept":
                for p in (self, other):
                    p.queue.append(dict(type="connected", peer=p.other.id))
                    p.state("ready")
            case "voice_call":
                if self.n != (2 if self.call == 0 else 1):
                    raise AssertionError("wrong caller")
                first = 3 if self.fault == "descending" else 1
                self.call = other.call = first if self.n == 2 else 2
                self.sequence = other.sequence = 0
                self.state("dialing")
                other.state("ringing")
            case "voice_accept":
                if self.n % 2 != self.call % 2 or cmd["call"] != self.call:
                    raise AssertionError("wrong answer")
                self.state("active")
                other.state("active")
            case "voice_frame":
                self.forward(cmd["data"])
                if self.fault == "leak" and getattr(other, "muted", False):
                    other.forward(cmd["data"])
            case "voice_mute":
                self.muted = cmd["muted"]
                self.state("active", self.muted)
            case "send":
                other.queue.append(dict(type="message", peer=self.id, tag=cmd["tag"], text=cmd["text"]))
                if self.fault != "lost ack":
                    self.queue.append(dict(type="delivered", tag=cmd["tag"]))
            case "voice_end":
                if self.n % 2 != self.call % 2 or cmd["call"] != self.call:
                    raise AssertionError("wrong hangup")
                for p in (self, other):
                    p.state("ended")
                    p.state("ready")
            case "disconnect":
                other.state("unavailable")
                for p in (self, other):
                    p.queue.append(dict(type="disconnected", reason="ended"))
            case _:
                raise AssertionError("unexpected command")

    def forward(self, data):
        if self.fault == "return silence" and self.n == self.call == 2:
            data = base64.b64encode(bytes(640)).decode()
        self.other.queue.append(dict(type="voice_frame", session=self.other.session, call=self.call,
                                     seq=self.sequence, data=data))
        self.sequence += 1


class Call(unittest.TestCase):
    def test_guard_precedes_io(self):
        guard = Mock(side_effect=PermissionError)
        with (patch.dict(sys.modules, lab_guard=SimpleNamespace(in_guest=guard)),
              patch.object(lab.tempfile, "TemporaryDirectory") as temp,
              self.assertRaises(PermissionError)):
            lab.exercise(None, None, None, None)
        temp.assert_not_called()
        for value in (None, False, 1):
            with (self.subTest(value=value),
                  patch.dict(sys.modules, lab_guard=SimpleNamespace(in_guest=Mock(return_value=value))),
                  patch.object(lab.tempfile, "TemporaryDirectory") as temp,
                  self.assertRaisesRegex(RuntimeError, "isolated guest")):
                lab.exercise(None, None, None, None)
            temp.assert_not_called()

    def simulate(self, fault=None):
        headset = Headset(fault)
        peers, dirs = [], []
        self.marks = []
        self.now = 0

        def endpoint(helper, bind, *, voice):
            self.assertEqual((helper, bind, voice), ("/fake/helper", "127.0.0.1", True))
            dirs.append(os.environ["XDG_STATE_HOME"])
            peers.append(Endpoint(len(peers) + 1, fault))
            if len(peers) == 2:
                peers[0].other, peers[1].other = peers[1], peers[0]
            return peers[-1]

        def pause(delay):
            self.now += delay
            if fault == "early SCO" and peers[0].call == 2 and headset.opens == 1:
                headset.transmitted += 1

        old = os.environ.get("XDG_STATE_HOME")
        modules = dict(chat=SimpleNamespace(Endpoint=endpoint, Chat=Chat),
                       voice_lab=SimpleNamespace(Voice=Voice),
                       lab_guard=SimpleNamespace(in_guest=Mock(return_value=True)))
        with (patch.dict(sys.modules, modules),
              patch.object(lab.tempfile, "TemporaryDirectory",
                           side_effect=[nullcontext("/run/test1"), nullcontext("/run/test2")]),
              patch.object(lab, "monotonic", lambda: self.now), patch.object(lab, "sleep", pause)):
            try:
                lab.exercise(lambda: headset, headset, "/fake/helper", self.marks.append)
            finally:
                self.assertEqual(dirs, ["/run/test1", "/run/test2"])
                self.assertEqual(os.environ.get("XDG_STATE_HOME"), old)
                self.assertTrue(all(p.stopped for p in peers))
                self.assertIsNone(headset.next)
        self.assertEqual(headset.opens, 2)

    def test_complete(self):
        self.simulate()
        self.assertEqual(self.marks, ["iroh-connected", "iroh-active", "iroh-duplex", "iroh-muted",
                                     "iroh-resumed", "iroh-text", "iroh-return", "iroh-ended"])

    def test_return_requires_quiet_gaps_new_call_and_fresh_audio(self):
        for fault, reason in (("stuck 1", "timed out"), ("stuck 2", "timed out"),
                              ("early SCO", "unexpected SCO"), ("descending", "call mismatch"),
                              ("return silence", "missing downlink")):
            with self.subTest(fault=fault), self.assertRaisesRegex(RuntimeError, reason):
                self.simulate(fault)
            self.assertIn("iroh-text", self.marks)
            self.assertNotIn("iroh-return", self.marks)

    def test_refuse_wrong_link_mute_leak_or_missing_receipt(self):
        for fault, reason in (("wrong link", "unexpected endpoint"), ("leak", "uplink leaked"),
                              ("lost ack", "timed out")):
            with self.subTest(fault=fault), self.assertRaisesRegex(RuntimeError, reason):
                self.simulate(fault)
            self.assertNotIn("iroh-ended", self.marks)


if __name__ == "__main__":
    unittest.main()
