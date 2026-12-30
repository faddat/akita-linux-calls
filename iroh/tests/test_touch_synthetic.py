# SPDX-License-Identifier: GPL-2.0-only
"""In-memory synthetic calls only. No GTK, devices, transport or network."""

import base64
from math import pi, sin
from pathlib import Path
from queue import Queue
import struct
import sys
import threading
import time
import unittest
from unittest.mock import patch

IROH = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(IROH), str(IROH / "client")]
from session import Session  # noqa: E402
from touch import synthetic  # noqa: E402
import voice  # noqa: E402


TONE = struct.pack("<160h", *(int(9000 * sin(2 * pi * i / 16)) for i in range(160)))
PCM = TONE * 500


class ClockTest(unittest.TestCase):
    def test_absolute_deadlines_skip_stalls_and_interrupt(self):
        now = 0
        stopped = threading.Event()

        def wait(seconds):
            nonlocal now
            now += round(seconds * 1e9)
            return stopped.is_set()

        with (
            patch.object(synthetic, "monotonic_ns", lambda: now),
            patch.object(stopped, "wait", wait),
        ):
            slots = synthetic._slots(stopped)
            for i in range(501):
                self.assertEqual(next(slots), i)
                self.assertEqual(now, i * 20_000_000)
                now += 3_000_000  # Frame work should not accumulate as drift.
            now += 2_000_000_000
            self.assertEqual(next(slots), 600)
            self.assertEqual(next(slots), 601)
            self.assertEqual(now, 12_020_000_000)
            stopped.set()
            self.assertIsNone(next(slots, None))


class SyntheticTest(unittest.TestCase):
    def setUp(self):
        for name in ("_alsa", "_stream"):
            guard = patch.object(
                voice, name, side_effect=AssertionError("physical I/O")
            )
            mock = guard.start()
            self.addCleanup(guard.stop)
            self.addCleanup(mock.assert_not_called)
        self.sent, self.errors = Queue(), Queue()
        self.call = synthetic.SyntheticVoice(self.sent.put, self.errors.put, PCM)
        self.addCleanup(self.call.stop)

    def test_clip_boundaries_and_input_validation(self):
        for invalid in (None, "speech", bytearray(PCM), b"", PCM[:-1], PCM + b"x"):
            with self.assertRaises(ValueError):
                synthetic.SyntheticVoice(self.sent.put, self.errors.put, invalid)
        frame = voice._Frame()
        with (
            patch.object(synthetic, "_slots", return_value=iter((0, 1, 499, 500))),
            self.call._stream(True) as read,
        ):
            self.assertTrue(read(frame))
            first = tuple(frame)
            self.assertEqual(first[0], 0)
            self.assertTrue(read(frame))
            self.assertEqual(tuple(frame), struct.unpack("<160h", TONE))
            self.assertTrue(read(frame))
            self.assertEqual(frame[-1], 0)
            self.assertTrue(read(frame, flush=True))
            self.assertEqual(first, tuple(frame))
            self.assertFalse(read(frame))
        self.assertEqual(synthetic._rms([-32768] * 160), 1.0)
        self.assertEqual(synthetic._rms([0] * 160), 0.0)

    def test_packet_counters_reorder_duplicates_loss_and_freshness(self):
        call = self.call
        with voice._encoder() as encode:
            payloads = [encode(voice._Frame.from_buffer_copy(TONE)) for _ in range(5)]
        packets = [voice._HEADER.pack(1, i) + p for i, p in enumerate(payloads)]
        call.receive(packets[0])  # A call has to be answered first.
        self.assertIsNone(call.stats()["rx_age"])
        # Hold the playout worker while exercising an exact sequence.
        with call._lock:
            call.start()
            for bad in (
                None,
                b"",
                bytes(10),
                packets[0][:5],
                packets[0] + bytes(512),
                packets[0][:5] + b"\x00",
            ):
                call.receive(bad)
            self.assertEqual(call.stats()["rx_frames"], 0)
            self.assertFalse(call.stats()["fresh"])
            call._jitter.frames.clear()
            with patch.object(synthetic, "monotonic_ns", return_value=0):
                for i in (2, 0, 0, 1, 4):
                    call.receive(packets[i])
                self.assertTrue(call.stats()["fresh"])
            with voice._decoder() as decode:
                for i in range(3):
                    frame = call._jitter.pop()
                    self.assertEqual(frame, payloads[i])
                    decode(frame)
                missing = call._jitter.pop()
                self.assertIsNone(missing)
                self.assertGreater(synthetic._rms(decode(missing)), 0)
                self.assertEqual(call._jitter.pop(), payloads[4])
                for _ in range(call._jitter.PLC):
                    self.assertIsNone(call._jitter.pop())
                self.assertEqual(synthetic._rms(decode(call._jitter.pop())), 0)
            with patch.object(synthetic, "monotonic_ns", return_value=1_000_000_000):
                self.assertEqual(call.stats()["rx_frames"], 5)
                self.assertEqual(call.stats()["rx_age"], 1.0)
                self.assertFalse(call.stats()["fresh"])
            for i in range(100, 500):
                call.receive(voice._HEADER.pack(1, i) + payloads[0])
                self.assertLessEqual(len(call._jitter.frames), 12)
            self.assertTrue(call.stats()["fresh"])
        call.stop()
        self.assertFalse(call._jitter.frames)
        self.assertTrue(self.errors.empty())

    def test_session_answer_live_opus_mute_and_closed_counters(self):
        events = Queue()
        packets = []

        def send(kind, data=None):
            if kind == "audio":
                packets.append(base64.b64decode(data, validate=True))
                session.event({"type": kind, "data": data})

        def wait_until(condition):
            deadline = time.monotonic() + 3
            while not condition():
                self.assertLess(time.monotonic(), deadline)
                callback, args = events.get(timeout=2)
                callback(*args)

        session = Session(
            send,
            lambda post, error: synthetic.SyntheticVoice(post, error, PCM),
            lambda callback, *args: events.put((callback, args)),
            lambda: None,
        )
        session.event({"type": "ready"})
        session.event({"type": "connected", "incoming": True})
        session.event({"type": "control", "data": "call"})
        self.assertIsNone(session.voice)
        self.assertFalse(packets)
        session.answer()
        call = session.voice
        self.addCleanup(call.stop)
        call.start()
        wait_until(lambda: call.stats()["rx_level"] > 0.05)
        self.assertGreater(call.stats()["tx_level"], 0.05)
        self.assertEqual(voice._HEADER.unpack_from(packets[0]), (1, 0))
        self.assertTrue(all(5 < len(p) <= 512 for p in packets))
        self.assertEqual(call.stats()["rx_frames"], len(packets))
        self.assertTrue(call.stats()["fresh"])
        session.toggle_mute()
        start = len(packets)
        self.assertEqual(call.stats()["tx_level"], 0)
        wait_until(lambda: len(packets) >= start + 15)
        with voice._encoder() as silence:
            self.assertEqual(packets[start][5:], silence(voice._Frame()))
        self.assertLess(call.stats()["rx_level"], 0.005)
        self.assertTrue(call.stats()["fresh"])
        self.assertEqual(call.stats()["rx_frames"], len(packets))
        session.toggle_mute()
        wait_until(lambda: call.stats()["rx_level"] > 0.05)
        session.hangup()
        self.assertIsNone(session.voice)
        self.assertIsNone(call._pcm)
        result = call.stats()
        self.assertGreater(result["tx_frames"], 0)
        self.assertEqual(result["rx_frames"], len(packets))
        self.assertFalse(result["fresh"])
        self.assertEqual((result["tx_level"], result["rx_level"]), (0.0, 0.0))
        call.start()
        call.stop()
        call.receive(packets[-1])
        for key in ("tx_frames", "rx_frames"):
            self.assertEqual(call.stats()[key], result[key])
        self.assertFalse(any(worker.is_alive() for worker in call._workers))

    def test_codec_failure_is_sanitized_once(self):
        with patch.object(voice, "_opus", side_effect=OSError("private detail")):
            self.call.start()
            self.assertEqual(self.errors.get(timeout=2), "Voice audio unavailable")
            self.call.stop()
        self.assertTrue(self.errors.empty())
        self.assertIsNone(self.call._pcm)
        self.assertTrue(self.sent.empty())

    def test_stalled_sender_does_not_block_shutdown(self):
        entered, release = threading.Event(), threading.Event()

        def blocked(packet):
            entered.set()
            release.wait(3)

        self.call._submit = blocked
        self.addCleanup(release.set)
        self.call.start()
        self.assertTrue(entered.wait(2))
        with self.call._lock:
            self.assertTrue(
                self.call._lock.wait_for(lambda: len(self.call._outgoing) == 4, 2)
            )
        start = time.monotonic()
        self.call.stop()
        self.assertLess(time.monotonic() - start, 0.5)
        self.assertFalse(self.call._outgoing)
        release.set()
        self.call.stop()
        self.assertEqual(self.call.stats()["tx_frames"], 0)
        self.assertTrue(self.errors.empty())


if __name__ == "__main__":
    unittest.main()
