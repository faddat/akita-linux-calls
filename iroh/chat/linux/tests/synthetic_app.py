#!/usr/bin/python3
# SPDX-License-Identifier: GPL-2.0-only
"""Test-only GTK launcher. No device access. Use only with synthetic peers."""

from pathlib import Path
import struct
import sys
import time


def pattern(factor):
    return struct.pack("<320h", *((i * factor % 511) - 255 for i in range(320)))


LINUX = pattern(83)
PEERS = {LINUX: "LINUX", pattern(73): "ANDROID", pattern(97): "APPLE"}


class Synthetic:
    """One deterministic frame per 20 ms. Reject unexpected input without logging it."""

    def __init__(self, report):
        self.report = report
        self.running = self.muted = self.sent = False
        self.remote = None

    def start(self):
        self.running = True
        self.next_frame = time.monotonic()
        self.report("START")

    def mute(self, muted):
        if self.running and self.muted != muted:
            self.report("MUTE" if muted else "UNMUTE")
            self.sent = False
        self.muted = muted

    def capture(self):
        now = time.monotonic()
        if self.running and not self.muted and now >= self.next_frame:
            self.capture_ns = time.monotonic_ns()
            self.next_frame = max(self.next_frame + 0.020, now + 0.001)
            if not self.sent:
                self.report("TX")
                self.sent = True
            return LINUX

    def receive(self, frame):
        if not self.running:
            raise RuntimeError
        platform = PEERS.get(frame)
        if not platform or (self.remote and self.remote != platform):
            self.report("RX INVALID")
            raise ValueError
        if not self.remote:
            self.remote = platform
            self.report("RX " + platform)

    def stop(self):
        if self.running:
            self.running = False
            self.report("STOP")


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import app

    options = app.arguments()
    if not options.voice or options.headset_card is not None:
        raise SystemExit("Synthetic tests require --voice and no headset selection.")

    def factory():
        return Synthetic(lambda status: print("SYNTHETIC", status, flush=True))

    raise SystemExit(app.run(options, audio_factory=factory, audio_name="Synthetic audio"))
