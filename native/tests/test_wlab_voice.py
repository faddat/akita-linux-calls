# SPDX-License-Identifier: GPL-2.0-only
"""Run the guest conversation with in-memory peers, a virtual clock and no devices."""
import base64
from collections import deque
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_wlan_sim_chat as fixture  # noqa: E402

chat = fixture.chat


class Stream:
    """Reply to native stdio or to each individual ART request."""

    def __init__(self, station, fault, android=False):
        self.android = android
        self.fault = fault
        self.ready = fixture.ready(fixture.IP, 1) if station else fixture.ready(fixture.AP, 2)
        self.session = 1 if station else 2
        self.call = self.seq = 0
        self.muted = False
        self.commands = []
        self.events = deque()
        self.buffer = bytearray()

    def fileno(self):
        return 42

    def read(self, size):
        count = min(size, 171)
        data = self.buffer[:count]
        del self.buffer[:count]
        return bytes(data)

    def write(self, packet):
        line = packet[:-1]
        if self.android:
            reply = b"ok"
            if line == b"poll":
                reply = self.events.popleft() if self.events else b"empty"
            elif line not in (b"bounds", b"stop"):
                prefix, data = line.split(b" ", 1)
                if prefix not in (b"start", b"command"):
                    raise AssertionError
                self.command(json.loads(data))
            self.buffer.extend(reply + b"\n")
        else:
            self.command(json.loads(line))
        return len(packet)

    def emit(self, kind, **fields):
        data = json.dumps(dict(type=kind, **fields)).encode()
        if self.android:
            self.events.append(data)
        else:
            self.buffer.extend(data + b"\n")

    def state(self, state):
        self.emit("voice", state=state, session=f"{self.session:016x}", call=self.call,
                  peer=self.other.ready["id"], muted=self.muted)

    def command(self, cmd):
        kind = cmd["type"]
        self.commands.append(kind)
        if kind.startswith("voice_"):
            if cmd["session"] != f"{self.session:016x}" or cmd.get("call", self.call) != self.call:
                raise AssertionError
        if kind == "start":
            if cmd.get("voice") is not True:
                raise AssertionError
            self.emit("ready", **{k: v for k, v in self.ready.items() if k != "type"})
        elif kind == "connect":
            self.emit("connecting", peer=self.other.ready["id"])
            self.other.emit("incoming", peer=self.ready["id"])
        elif kind == "accept":
            for end in (self, self.other):
                end.emit("connected", peer=end.other.ready["id"])
                end.session += 2
                end.state("ready")
        elif kind == "voice_call":
            self.call = self.other.call = self.commands.count("voice_call")
            self.state("dialing")
            self.other.state("ringing")
        elif kind == "voice_accept":
            self.state("active")
            self.other.state("active")
        elif kind == "voice_mute":
            self.muted = cmd["muted"]
            self.state("active")
        elif kind == "voice_frame":
            self.frame(cmd["data"])
        elif kind == "voice_end":
            for end in (self, self.other):
                end.state("ended")
                end.call = 0
                end.state("ready")
        elif kind == "send":
            self.emit("delivered", tag=cmd["tag"])
            self.other.emit("message", peer=self.ready["id"], tag=cmd["tag"], text=cmd["text"])
        elif kind in ("decline", "disconnect"):
            if kind == "disconnect":
                self.other.state("unavailable")
            for end in (self, self.other):
                end.emit("disconnected", reason="ended" if kind == "disconnect" else "declined")
        elif kind == "stop":
            self.emit("stopped")
        else:
            raise AssertionError

    def frame(self, data):
        raw = base64.b64decode(data, validate=True)
        if len(raw) != 640:
            raise AssertionError
        _, phase, side, tick = raw[:4]
        if self.muted and self.fault != "leak":
            return
        if self.fault == "loss" and tick % 2:
            return
        if self.fault == "excess" and tick >= 11:
            return
        if self.fault == "reverse" and phase == 1 and side == 1:
            return
        if self.fault == "resume" and phase == 2 and side == 0:
            return
        if self.fault == "corrupt":
            data = base64.b64encode(raw[:-1] + b"!").decode()
        self.other.emit("voice_frame", data=data, seq=0 if self.fault == "replay" else self.seq,
                        call=123 if self.fault == "call" else self.call,
                        session=f"{self.session if self.fault == 'session' else self.other.session:016x}")
        self.seq += 1


class GuestVoice(unittest.TestCase):
    def setUp(self):
        self.lab = fixture.Fixture()
        self.addCleanup(self.lab.doCleanups)
        self.lab.setUp()
        chat.select.select.side_effect = lambda r, w, x, t: ([s for s in r if t or s.buffer], w, x)

    def exercise(self, android, fault=None):
        self.lab.markers.clear()
        cmdline = "wlab.virtual=1 wlab.voice=1" + (" wlab.art=1" if android else "")
        self.lab.files["/proc/cmdline"].read_text = lambda: cmdline
        a, b = Stream(True, fault), Stream(False, fault, android)
        a.other, b.other = b, a
        self.lab.local.stdin = self.lab.local.stdout = a
        self.lab.sock.makefile.return_value.__enter__.return_value = b
        chat.time.monotonic.return_value = 0

        def advance(delay):
            chat.time.monotonic.return_value += 10 if fault == "stall" else delay

        chat.time.sleep.side_effect = advance
        chat.exercise(fixture.IP, self.lab.markers.append)
        self.assertLess(chat.time.monotonic(), 20)
        self.assertFalse(a.buffer or b.buffer or b.events)
        return a, b

    def test_only_unambiguous_opt_in(self):
        self.assertEqual(chat.check_station(fixture.IP), (False, False))
        for flag in ("wlab.voice", "wlab.voice=0", "wlab.voice=yes", "wlab.voice=1 wlab.voice=1"):
            self.lab.files["/proc/cmdline"].read_text = lambda: "wlab.virtual=1 " + flag
            with self.assertRaises(ValueError):
                chat.exercise(fixture.IP, self.lab.markers.append)
        self.lab.socket.socket.assert_not_called()

    def test_full_duplex_and_half_loss_both_transports(self):
        for android in (False, True):
            for fault in (None, "loss"):
                with self.subTest(android=android, fault=fault):
                    peers = self.exercise(android, fault)
                    markers = ["IROH_TWO_PEERS"] + (["ART_BRIDGE"] if android else [])
                    self.assertEqual(self.lab.markers, markers + [
                        "DECLINED", "WPA2_VOICE_IN", "WPA2_CHAT_IN", "WPA2_VOICE_OUT", "WPA2_CHAT_OUT"])
                    for endpoint in peers:
                        self.assertEqual(endpoint.commands.count("send"), 2)
                        self.assertEqual(endpoint.commands.count("voice_call"), 2)
                        self.assertEqual(endpoint.commands.count("voice_accept"), 1)
                        self.assertEqual(endpoint.commands.count("voice_end"), 2)
                        self.assertEqual(endpoint.commands.count("voice_mute"), 2)
                        self.assertEqual(endpoint.commands.count("voice_frame"), 144)

    def test_bad_media_or_deadline_never_reports_success(self):
        for android in (False, True):
            for fault in ("leak", "corrupt", "replay", "call", "session", "excess",
                          "resume", "reverse", "stall"):
                with self.subTest(android=android, fault=fault), self.assertRaises(ValueError):
                    self.exercise(android, fault)
                self.assertEqual(self.lab.markers[-1], "DECLINED")
                self.assertFalse(chat.STATION.exists() or chat.ACCESS_POINT.exists())


if __name__ == "__main__":
    unittest.main()
