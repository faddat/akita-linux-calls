# SPDX-License-Identifier: GPL-2.0-only
"""Synthetic in-memory frames only. Linux additionally tests ALSA's null PCM."""
from contextlib import contextmanager
import ctypes as C
import errno
import math
from pathlib import Path
import queue
import sys
import threading
import time
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "client"))
import voice  # noqa: E402


def tone(freq=500, number=0):
    phase = 2 * math.pi * freq / 8000
    return voice._Frame(*(round(6000 * math.sin(phase * (160 * number + i))) for i in range(160)))


def packet(seq, data):
    return voice._HEADER.pack(1, seq) + data


class CodecTest(unittest.TestCase):
    def test_steady_state_mute_at_lab_frequencies(self):
        for freq in (470, 830):
            with self.subTest(freq=freq), voice._encoder() as encode, voice._decoder() as decode:
                levels = []
                for muted in (False, True, False):
                    power = 0
                    for n in range(100):
                        frame = voice._Frame() if muted else tone(freq, n)
                        output = decode(encode(frame, reset=n == 0))
                        if n >= 10:  # Exclude the first 200 ms of each transition.
                            power += sum(x * x for x in output)
                    levels.append(math.sqrt(power / (90 * 160)))
                active = min(levels[0], levels[2])
                self.assertGreater(active, 500)
                self.assertLessEqual(levels[1], active / 100)  # At least 40 dB.

    def test_actual_opus_and_concealment(self):
        with voice._encoder() as encode, voice._decoder() as decode, voice._decoder() as reference:
            for _ in range(15):
                data = encode(tone())
                self.assertTrue(1 <= len(data) <= 507)
                self.assertEqual(voice._opus().opus_packet_get_nb_samples(data, len(data), 8000), 160)
                samples = decode(data)
                self.assertEqual(bytes(samples), bytes(reference(data)))
            self.assertGreater(max(samples), 2500)
            for bad in (None, b"\x00", b"\xff"):
                # Lost, 10 ms and malformed packets all request one 20 ms PLC frame.
                concealed = decode(bad)
                self.assertEqual(bytes(concealed), bytes(reference(None)))
                self.assertEqual(len(concealed), 160)
            self.assertEqual(bytes(decode(b"")), bytes(320))


class JitterTest(unittest.TestCase):
    def test_reorder_rollover_duplicates_and_late_packets(self):
        buf = voice._Jitter()
        buf.put(0, b"b")
        buf.put(0xFFFFFFFF, b"a")
        buf.put(0, b"duplicate")
        buf.put(2, b"d")
        self.assertEqual(buf.pop(), b"a")
        self.assertEqual(buf.pop(), b"b")
        self.assertIsNone(buf.pop())
        buf.put(1, b"late")
        self.assertEqual(buf.pop(), b"d")
        self.assertFalse(buf.frames)

    def test_prefill_starvation_and_discontinuity(self):
        buf = voice._Jitter()
        buf.put(5, b"first")
        for _ in range(buf.PREFILL):
            self.assertEqual(buf.pop(), b"")
        self.assertEqual(buf.pop(), b"first")
        for _ in range(buf.PLC):
            self.assertIsNone(buf.pop())
        self.assertEqual(buf.pop(), b"")
        buf.put(5, b"replay")
        self.assertFalse(buf.frames)
        for n in range(100, 500):
            buf.put(n, b"data")
            self.assertLessEqual(len(buf.frames), buf.WINDOW)
        self.assertGreaterEqual(min(buf.frames), 500 - buf.WINDOW)
        self.assertEqual(buf.pop(), b"data")


class StreamTest(unittest.TestCase):
    def test_partial_io_interruption_overrun_and_cleanup(self):
        lib = Mock()
        for name in ("open", "set_params", "start", "drop", "prepare", "close", "wait"):
            getattr(lib, "snd_pcm_" + name).return_value = 0
        sizes = iter([-errno.EAGAIN, 20, -errno.EINTR, -errno.EPIPE, 30, 130, -errno.EIO])

        def read(_pcm, address, remaining):
            n = next(sizes)
            if n > 0:
                self.assertLessEqual(n, remaining)
                C.memset(address, n, n * 2)
            return n

        lib.snd_pcm_readi.side_effect = read
        with patch.object(voice, "_alsa", return_value=lib), self.assertRaises(RuntimeError):
            with voice._stream(True, threading.Event()) as pump:
                frame = voice._Frame()
                self.assertTrue(pump(frame, flush=True))
                self.assertEqual(bytes(frame), bytes([30]) * 60 + bytes([130]) * 260)
                pump(frame)
        self.assertEqual(lib.snd_pcm_open.call_args.args[1:], (b"hw:Loopback,0,0", 1, 1))
        self.assertEqual(lib.snd_pcm_set_params.call_args.args[1:], (2, 3, 1, 8000, 0, 80000))
        self.assertEqual(lib.snd_pcm_prepare.call_count, 2)
        self.assertEqual(lib.snd_pcm_start.call_count, 3)
        lib.snd_pcm_wait.assert_called_once()
        lib.snd_pcm_close.assert_called_once()

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux ALSA only")
    def test_alsa_null(self):
        stop = threading.Event()
        with patch.object(voice, "_DEVICE", b"null"):
            with voice._stream(True, stop) as capture, voice._stream(False, stop) as play:
                frame = voice._Frame()
                for i in range(8):
                    self.assertTrue(capture(frame, flush=i == 4))
                    self.assertTrue(play(frame))
                stop.set()
                self.assertFalse(capture(frame))
                self.assertFalse(play(frame))


class VoiceTest(unittest.TestCase):
    """Step capture and playback independently without sleeping for frame timing."""

    def setUp(self):
        self.reads, self.writes = queue.Queue(), queue.Queue()
        self.inputs, self.ticks = queue.Queue(), queue.Queue()
        self.packets, self.errors = queue.Queue(), queue.Queue()
        self.closed = [threading.Event(), threading.Event()]
        streams = patch.object(voice, "_stream", self.stream)
        streams.start()
        self.addCleanup(streams.stop)
        self.call = voice.Voice(self.packets.put, self.errors.put)
        self.addCleanup(self.call.stop)

    @contextmanager
    def stream(self, capture, stopped):
        def transfer(frame, flush=False):
            if capture:
                self.reads.put(flush)
            else:
                self.writes.put(bytes(frame))
            source = self.inputs if capture else self.ticks
            while not stopped.is_set():
                try:
                    source.get(timeout=0.01)
                except queue.Empty:
                    continue
                if capture:
                    frame[:] = tone()
                return True
            return False

        try:
            yield transfer
        finally:
            self.closed[capture].set()

    def test_call_lifetime_mute_and_reverse_audio(self):
        call = self.call
        call.receive(packet(0, b"early"))
        self.assertFalse(call._jitter.frames)
        self.assertTrue(self.reads.empty() and self.writes.empty())
        call.start()
        call.start()
        self.assertFalse(self.reads.get(timeout=2))
        self.assertEqual(self.writes.get(timeout=2), bytes(320))
        for bad in (None, "audio", b"", packet(1, b""), packet(1, bytes(508)), bytes(64)):
            call.receive(bad)
        self.assertFalse(call._jitter.frames)

        self.inputs.put(True)
        live = self.packets.get(timeout=2)
        self.assertLessEqual(len(live), 512)
        self.assertEqual(voice._HEADER.unpack_from(live), (1, 0))
        self.assertFalse(self.reads.get(timeout=2))
        call.mute(True)
        self.inputs.put(True)  # In flight at mute. This one must be discarded.
        self.assertFalse(self.reads.get(timeout=2))
        self.inputs.put(True)
        muted = self.packets.get(timeout=2)
        with voice._encoder() as clean:
            self.assertEqual(muted, packet(1, clean(voice._Frame())))
        self.assertNotEqual(live[5:], muted[5:])

        with voice._encoder() as other:
            for seq in range(3):
                call.receive(packet(seq, other(tone())))
        self.ticks.put(True)
        self.assertNotEqual(self.writes.get(timeout=2), bytes(320))

        self.assertFalse(self.reads.get(timeout=2))
        call.mute(False)
        self.inputs.put(True)
        self.assertTrue(self.reads.get(timeout=2))  # Flush buffered muted samples.
        self.inputs.put(True)
        self.assertEqual(self.packets.get(timeout=2), packet(2, live[5:]))
        call.stop()
        call.stop()
        call.receive(packet(6, b"late"))
        call.start()  # A retired call can never reopen audio.
        self.assertTrue(all(x.is_set() for x in self.closed))
        self.assertFalse(any(x.is_alive() for x in call._workers))
        self.assertFalse(call._jitter.frames)
        self.assertTrue(self.errors.empty() and self.packets.empty())

    def test_stalled_sender_does_not_hold_pcm_open(self):
        entered, release = threading.Event(), threading.Event()

        def blocked(_packet):
            entered.set()
            release.wait(3)

        self.addCleanup(release.set)
        self.call._on_packet = blocked
        self.call.start()
        self.inputs.put(True)
        self.assertTrue(entered.wait(2))
        self.reads.get(timeout=2)
        for _ in range(12):
            self.reads.get(timeout=2)
            self.inputs.put(True)
        self.reads.get(timeout=2)
        self.assertEqual(len(self.call._outgoing), 4)
        self.call.mute(True)
        self.assertFalse(self.call._outgoing)
        start = time.monotonic()
        self.call.stop()
        self.assertLess(time.monotonic() - start, 0.5)
        self.assertTrue(all(x.is_set() for x in self.closed))
        self.assertTrue(self.errors.empty())

    def test_worker_failure_is_sanitized_once(self):
        with patch.object(voice, "_stream", side_effect=OSError("private detail")):
            self.call.start()
            self.assertEqual(self.errors.get(timeout=2), "Voice audio unavailable")
            self.call.stop()
            self.assertTrue(self.errors.empty())
            self.assertFalse(any(x.is_alive() for x in self.call._workers))


if __name__ == "__main__":
    unittest.main()
