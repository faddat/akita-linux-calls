# SPDX-License-Identifier: GPL-2.0-only
"""A per-call, memory-only Voice backend for a 10 s synthetic speech loop."""

from array import array
from contextlib import contextmanager
from math import sqrt
import sys
from time import monotonic_ns

import voice


_NS = 1_000_000_000
_PERIOD = _NS * voice._SAMPLES // voice._RATE
_FRAME_BYTES = 2 * voice._SAMPLES
_CLIP_BYTES = 10 * voice._RATE * 2


def _loop(pcm):
    if not isinstance(pcm, bytes) or len(pcm) != _CLIP_BYTES:
        raise ValueError("Expected 10 seconds of 8 kHz mono S16_LE synthetic speech")
    samples = array("h")
    samples.frombytes(pcm)
    if sys.byteorder != "little":
        samples.byteswap()
    # Fade the outer 5 ms to zero so even a nonzero endpoint wraps cleanly.
    fade = voice._RATE // 200
    for i in range(fade):
        for pos in (i, -1 - i):
            samples[pos] = samples[pos] * i // (fade - 1)
    return memoryview(samples).cast("B")


def _slots(stopped):
    """Absolute deadlines. A late worker resumes at the nearest live slot."""
    origin = monotonic_ns()
    slot = 0
    while not stopped.is_set():
        remaining = origin + slot * _PERIOD - monotonic_ns()
        if remaining > 0 and stopped.wait(remaining / _NS):
            return
        elapsed = monotonic_ns() - origin
        slot = max(slot, (elapsed + _PERIOD // 2) // _PERIOD)
        yield slot
        slot += 1


def _rms(frame):
    return sqrt(sum(sample * sample for sample in frame) / voice._SAMPLES) / 32768


class _MeteredJitter(voice._Jitter):
    """Voice.receive calls put under the call lock after validating framing."""

    def __init__(self):
        super().__init__()
        self.received = 0
        self.last_rx = None

    def put(self, number, payload):
        try:
            duration = voice._opus().opus_packet_get_nb_samples(
                payload, len(payload), voice._RATE
            )
        except (OSError, AttributeError):
            # A missing codec at startup is reported by the Voice workers.
            return
        if duration == voice._SAMPLES:
            self.received += 1
            self.last_rx = monotonic_ns()
        super().put(number, payload)


class SyntheticVoice(voice.Voice):
    """Use with Session as lambda send, error: SyntheticVoice(send, error, pcm).

    Each direction has a monotonic playout clock. The existing Voice workers
    own Opus, sequence numbers, mute transitions, jitter, PLC and shutdown.
    No device, file, network or GTK access occurs here.
    """

    def __init__(self, on_packet, on_error, pcm):
        self._pcm = _loop(pcm)
        self._submit = on_packet
        self._tx_frames = 0
        self._tx_level = self._rx_level = 0.0
        super().__init__(self._sent, on_error)
        self._jitter = _MeteredJitter()

    def _sent(self, packet):
        self._submit(packet)
        with self._lock:
            if not self._stopped.is_set():
                self._tx_frames += 1

    @contextmanager
    def _stream(self, capture):
        # Voice uses this same hook for both directions. A mute flush needs
        # no special action because there is no buffered device input.
        ticks = _slots(self._stopped)

        def pump(frame, flush=False):
            slot = next(ticks, None)
            with self._lock:
                if slot is None or self._stopped.is_set():
                    return False
                if capture:
                    start = slot * _FRAME_BYTES % _CLIP_BYTES
                    memoryview(frame).cast("B")[:] = self._pcm[
                        start : start + _FRAME_BYTES
                    ]
                    self._tx_level = 0.0 if self._muted else _rms(frame)
                else:
                    self._rx_level = _rms(frame)
                return True

        yield pump

    def _shutdown(self):
        with self._lock:
            changed = super()._shutdown()
            self._pcm = None
            self._tx_level = self._rx_level = 0.0
            return changed

    def stats(self):
        """Return linear RMS and cumulative counts, retained after stop.

        TX counts successful handoffs to Session, before transport delivery.
        RX counts 20 ms datagrams before jitter rejection, including muted,
        duplicate and late packets. PLC and idle ticks do not increment it.
        """
        with self._lock:
            last = self._jitter.last_rx
            age = None if last is None else (monotonic_ns() - last) / _NS
            fresh = not self._stopped.is_set() and age is not None and age < 1.0
            return {
                "tx_level": 0.0 if self._muted else self._tx_level,
                "rx_level": self._rx_level if fresh else 0.0,
                "tx_frames": self._tx_frames,
                "rx_frames": self._jitter.received,
                "fresh": fresh,
                "rx_age": age,
            }
