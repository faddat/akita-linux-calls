# SPDX-License-Identifier: GPL-2.0-only
"""One explicitly selected USB audio card. Never fall back to system audio."""

from collections import deque
from contextlib import contextmanager
import ctypes as C
import errno
from functools import cache
import os
from pathlib import Path
import stat
import threading
import time

from voice_lab import FRAME_AGE_NS, FRAME_BYTES


SAMPLES = FRAME_BYTES // 2


def require(ok):
    if not ok:
        raise OSError("Headset unavailable")


def identity(card, *, check_access=False):
    """Check kernel identity only. Do not open either PCM device."""
    require(type(card) is int and 0 <= card < 32)
    sound = Path("/sys/class/sound")
    root = (sound / f"card{card}").resolve(strict=True)
    device = (root / "device").resolve(strict=True)
    driver = Path("/sys/bus/usb/drivers/snd-usb-audio").resolve(strict=True)
    require((device / "driver").resolve(strict=True) == driver)
    require((device / "bInterfaceClass").read_text().strip() == "01")
    result = [root, root.stat().st_ino, (device.parent / "devnum").read_text().strip()]
    for direction in ("c", "p"):
        name = f"pcmC{card}D0{direction}"
        pcm = (sound / name).resolve(strict=True)
        require(pcm.parent == root and pcm.name == name)
        node = Path("/dev/snd") / name
        meta = node.lstat()
        require(stat.S_ISCHR(meta.st_mode))
        expected = f"{os.major(meta.st_rdev)}:{os.minor(meta.st_rdev)}"
        require((pcm / "dev").read_text().strip() == expected)
        if check_access:
            require(os.access(node, os.R_OK | os.W_OK))
        result.append((meta.st_dev, meta.st_ino, meta.st_rdev))
    return tuple(result)


def headset(card):
    if card is None:
        candidates = []
        for index in range(32):
            try:
                candidates.append((index, identity(index)))
            except OSError:
                continue
        require(len(candidates) == 1)
        card, pinned = candidates[0]
    else:
        pinned = identity(card)
    return Headset(card, pinned), f"USB headset · card {card}"


class Headset:
    consent = "Call or Answer allows headset microphone and playback once both people agree."

    def __init__(self, card, pinned):
        self.card, self.pinned = card, pinned

    def check_permission(self):
        require(identity(self.card, check_access=True) == self.pinned)

    def __call__(self):
        return Audio(self.card, self.pinned)


@cache
def alsa():
    lib = C.CDLL("libasound.so.2")
    ptr, num, uint = C.c_void_p, C.c_int, C.c_uint

    def bind(name, result, *args):
        function = getattr(lib, "snd_pcm_" + name)
        function.argtypes = args
        function.restype = result

    bind("open", num, C.POINTER(ptr), C.c_char_p, num, num)
    bind("set_params", num, ptr, num, num, uint, uint, num, uint)
    for name in ("prepare", "start", "drop", "close"):
        bind(name, num, ptr)
    for name in ("readi", "writei"):
        bind(name, C.c_long, ptr, ptr, C.c_ulong)
    bind("info_malloc", num, C.POINTER(ptr))
    bind("info_free", None, ptr)
    bind("info", num, ptr, ptr)
    for name in ("card", "stream", "device", "subdevice"):
        bind("info_get_" + name, num, ptr)
    return lib


@contextmanager
def stream(lib, card, capture):
    pcm, info = C.c_void_p(), C.c_void_p()
    # plughw resamples e.g. 48 kHz stereo USB hardware on the selected card.
    name = f"plughw:{card},0,0".encode("ascii")
    require(lib.snd_pcm_open(C.byref(pcm), name, int(capture), 1) == 0)  # NONBLOCK
    try:
        # S16_LE, RW_INTERLEAVED, mono, software resampling, 60 ms buffer.
        require(lib.snd_pcm_set_params(pcm, 2, 3, 1, 16000, 1, 60000) == 0)
        require(lib.snd_pcm_info_malloc(C.byref(info)) == 0)
        try:
            require(lib.snd_pcm_info(pcm, info) == 0 and lib.snd_pcm_info_get_card(info) == card
                    and lib.snd_pcm_info_get_stream(info) == int(capture)
                    and lib.snd_pcm_info_get_device(info) == lib.snd_pcm_info_get_subdevice(info) == 0)
        finally:
            lib.snd_pcm_info_free(info)
        yield pcm
    finally:
        lib.snd_pcm_drop(pcm)
        lib.snd_pcm_close(pcm)


class Audio:
    """One worker owns both nonblocking handles. GTK never waits for PCM I/O."""

    def __init__(self, card, pinned):
        self.card, self.pinned = card, pinned
        self.lock = threading.Lock()
        self.stopped = threading.Event()
        self.worker = threading.Thread(target=self._run, daemon=True)
        self.playback = deque(maxlen=3)
        self.recorded = None
        self.capture_ns = None
        self.muted = False
        self.generation = 0
        self.poll_time = time.monotonic()

    def start(self):
        self.worker.start()

    def stop(self):
        self.stopped.set()
        with self.lock:
            self.recorded = None
            self.playback.clear()
        if self.worker.is_alive():
            self.worker.join(timeout=0.075)

    def mute(self, muted):
        with self.lock:
            self.generation += 1
            self.muted = muted
            self.recorded = None

    def receive(self, pcm):
        self.receive_before(pcm, time.monotonic_ns() + FRAME_AGE_NS)

    def receive_before(self, pcm, expires_ns):
        with self.lock:
            require(not self.stopped.is_set() and len(pcm) == FRAME_BYTES)
            now = time.monotonic_ns()
            if now < expires_ns:
                self.playback.append((min(expires_ns, now + FRAME_AGE_NS), pcm))

    def _heartbeat_locked(self):
        # GTK may resume before the worker after a shared stall. Neither may
        # revive an expired call, and only GTK may advance the heartbeat.
        now = time.monotonic()
        if now - self.poll_time >= 1:
            self.stopped.set()
            self.recorded = None
            self.playback.clear()
        require(not self.stopped.is_set())
        return now

    def capture(self):
        with self.lock:
            self.poll_time = self._heartbeat_locked()
            packet, self.recorded = self.recorded, None
            if packet and not self.muted and time.monotonic_ns() - packet[0] < FRAME_AGE_NS:
                self.capture_ns = packet[0]
                return packet[1]

    def _check(self):
        require(not self.stopped.is_set() and identity(self.card, check_access=True) == self.pinned)

    def _run(self):
        try:
            self._check()
            lib = alsa()
            with stream(lib, self.card, True) as mic:
                self._check()
                with stream(lib, self.card, False) as output:
                    self._check()
                    self._pump(lib, mic, output)
        except Exception:
            # GTK sees a fixed failure on its next poll. Never print device errors.
            pass
        finally:
            self.stopped.set()

    def _pump(self, lib, mic, output):
        generation = -1
        recording = False
        captured = C.create_string_buffer(FRAME_BYTES)
        playback = None
        check_at = 0
        stalled = None
        last_write = None
        while not self.stopped.wait(0.003):
            now = time.monotonic()
            if now >= check_at:
                self._check()
                check_at = now + 0.25
            with self.lock:
                now = self._heartbeat_locked()
                muted, revision = self.muted, self.generation
                while playback is None and self.playback:
                    expires_ns, data = self.playback.popleft()
                    if time.monotonic_ns() < expires_ns:
                        playback = C.create_string_buffer(data, FRAME_BYTES)
                        written = 0
            if revision != generation:
                # Flush hardware and partial frames on both mute and unmute.
                if recording:
                    require(lib.snd_pcm_drop(mic) == 0)
                    C.memset(captured, 0, FRAME_BYTES)
                recording = not muted
                generation = revision
                if recording and not self.stopped.is_set():
                    require(lib.snd_pcm_prepare(mic) == 0 and lib.snd_pcm_start(mic) == 0)
                    read, last = 0, now
            if recording and not self.stopped.is_set():
                if not read:
                    captured_ns = time.monotonic_ns()
                count = lib.snd_pcm_readi(mic, C.byref(captured, 2 * read), SAMPLES - read)
                require(count >= 0 or count in (-errno.EAGAIN, -errno.EINTR))
                require(now - last < 1)
                read += max(count, 0)
                if read == SAMPLES:
                    with self.lock:
                        if not self.stopped.is_set() and self.generation == revision:
                            self.recorded = captured_ns, captured.raw
                    read, last = 0, now
            # A short burst can fall below ALSA's automatic start threshold.
            # Discard it after a gap instead of replaying it on the next burst.
            if last_write is not None and now - last_write > 0.12:
                require(lib.snd_pcm_drop(output) == 0 and lib.snd_pcm_prepare(output) == 0)
                last_write = None
            if playback is not None and not self.stopped.is_set():
                if time.monotonic_ns() >= expires_ns:
                    playback = None
                    continue
                count = lib.snd_pcm_writei(output, C.byref(playback, 2 * written), SAMPLES - written)
                if count == -errno.EPIPE:  # An idle remote microphone can underrun playback.
                    require(lib.snd_pcm_prepare(output) == 0)
                    written = 0
                else:
                    require(count >= 0 or count in (-errno.EAGAIN, -errno.EINTR))
                    written += max(count, 0)
                    if written == SAMPLES:
                        playback = None
                if count > 0:
                    stalled = None
                    last_write = now
                elif stalled is None:
                    stalled = now
                else:
                    require(now - stalled < 1)
