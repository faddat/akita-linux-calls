# SPDX-License-Identifier: GPL-2.0-only
"""Per-call Opus audio for the Akita snd-aloop lab. No device is opened on import."""
from collections import deque
from contextlib import contextmanager
import ctypes as C
import errno
from functools import cache
import struct
import sys
import threading
import time


_DEVICE = b"hw:Loopback,0,0"
_RATE = 8000
_SAMPLES = _RATE // 50
_Frame = C.c_int16 * _SAMPLES
_HEADER = struct.Struct("!BI")
_VERSION = 1
_MAX_PACKET = 512
_MASK = (1 << 32) - 1
_XRUN = (-errno.EPIPE, -getattr(errno, "ESTRPIPE", errno.EPIPE))


def _bind(lib, name, result, *args):
    fn = getattr(lib, name)
    fn.restype = result
    fn.argtypes = args


@cache
def _opus():
    if sys.platform == "darwin":  # Codec tests on a Mac with Homebrew Opus.
        from ctypes.util import find_library
        name = find_library("opus") or "/opt/homebrew/lib/libopus.dylib"
    else:
        name = "libopus.so.0"
    lib = C.CDLL(name)
    ptr, num = C.c_void_p, C.c_int
    _bind(lib, "opus_encoder_create", ptr, num, num, num, C.POINTER(num))
    _bind(lib, "opus_decoder_create", ptr, num, num, C.POINTER(num))
    _bind(lib, "opus_encoder_destroy", None, ptr)
    _bind(lib, "opus_decoder_destroy", None, ptr)
    _bind(lib, "opus_encoder_ctl", num, ptr, num)  # Fixed arguments before varargs.
    _bind(lib, "opus_encode", num, ptr, ptr, num, ptr, num)
    _bind(lib, "opus_decode", num, ptr, C.c_char_p, num, ptr, num, num)
    _bind(lib, "opus_packet_get_nb_samples", num, C.c_char_p, num, num)
    return lib


def _check(code):
    if code < 0:
        raise RuntimeError("Audio operation failed")


@contextmanager
def _encoder():
    lib = _opus()
    error = C.c_int()
    enc = lib.opus_encoder_create(_RATE, 1, 2048, C.byref(error))  # APPLICATION_VOIP
    if not enc:
        raise RuntimeError("Cannot create encoder")
    try:
        _check(lib.opus_encoder_ctl(enc, 4002, C.c_int(16000)))  # SET_BITRATE
        buf = C.create_string_buffer(_MAX_PACKET - _HEADER.size)

        def encode(frame, reset=False):
            if reset:
                # Clear Opus lookahead so a muted packet can't contain earlier PCM.
                _check(lib.opus_encoder_ctl(enc, 4028))  # RESET_STATE
            size = lib.opus_encode(enc, frame, _SAMPLES, buf, len(buf))
            _check(size)
            return buf.raw[:size]

        yield encode
    finally:
        lib.opus_encoder_destroy(enc)


@contextmanager
def _decoder():
    lib = _opus()
    error = C.c_int()
    dec = lib.opus_decoder_create(_RATE, 1, C.byref(error))
    if not dec:
        raise RuntimeError("Cannot create decoder")
    try:
        def decode(payload):
            frame = _Frame()
            if payload == b"":  # Idle, prefill or extended outage.
                return frame
            if payload and lib.opus_packet_get_nb_samples(payload, len(payload), _RATE) == _SAMPLES:
                if lib.opus_decode(dec, payload, len(payload), frame, _SAMPLES, 0) == _SAMPLES:
                    return frame
            # Missing, malformed or wrong-duration packet. Ask Opus to conceal it.
            _check(lib.opus_decode(dec, None, 0, frame, _SAMPLES, 0))
            return frame

        yield decode
    finally:
        lib.opus_decoder_destroy(dec)


@cache
def _alsa():
    lib = C.CDLL("libasound.so.2")
    ptr, num, uint = C.c_void_p, C.c_int, C.c_uint
    _bind(lib, "snd_pcm_open", num, C.POINTER(ptr), C.c_char_p, num, num)
    _bind(lib, "snd_pcm_set_params", num, ptr, num, num, uint, uint, num, uint)
    for name in ("prepare", "start", "drop", "close"):
        _bind(lib, "snd_pcm_" + name, num, ptr)
    for name in ("readi", "writei"):
        _bind(lib, "snd_pcm_" + name, C.c_long, ptr, ptr, C.c_ulong)
    _bind(lib, "snd_pcm_wait", num, ptr, num)
    return lib


@contextmanager
def _stream(capture, stopped, *, device=None, resample=False, verify=None):
    """Keep a nonblocking PCM handle and all operations on its owning worker."""
    lib, pcm = _alsa(), C.c_void_p()
    transfer = lib.snd_pcm_readi if capture else lib.snd_pcm_writei
    if stopped.is_set():
        raise RuntimeError("Audio stopped")
    target = _DEVICE if device is None else device
    _check(lib.snd_pcm_open(C.byref(pcm), target, int(capture), 1))  # NONBLOCK
    try:
        # S16_LE, RW_INTERLEAVED, mono, 80 ms buffer.
        _check(lib.snd_pcm_set_params(pcm, 2, 3, 1, _RATE, int(resample), 80000))
        if verify is not None:
            verify(lib, pcm, capture)
        if stopped.is_set():
            raise RuntimeError("Audio stopped")
        if capture:
            _check(lib.snd_pcm_start(pcm))

        def prepare():
            _check(lib.snd_pcm_prepare(pcm))
            if capture:
                _check(lib.snd_pcm_start(pcm))

        def pump(frame, flush=False):
            if flush:  # Discard the kernel capture backlog when unmuting.
                _check(lib.snd_pcm_drop(pcm))
                prepare()
            offset = 0
            while not stopped.is_set():
                count = transfer(pcm, C.byref(frame, offset * 2), _SAMPLES - offset)
                if count > 0:
                    offset += count
                    if offset == _SAMPLES:
                        return True
                    continue
                if count in (0, -errno.EAGAIN):
                    count = lib.snd_pcm_wait(pcm, 20)
                if count in _XRUN:
                    prepare()
                    offset = 0
                elif count not in (-errno.EINTR, -errno.EAGAIN):
                    _check(count)
            return False

        yield pump
    finally:
        lib.snd_pcm_drop(pcm)  # Never drain speech after a hangup.
        lib.snd_pcm_close(pcm)


class _Jitter:
    """One bounded sequence window. The playback PCM provides the clock."""
    WINDOW = 12
    PREFILL = 3
    PLC = 5

    def __init__(self):
        self.frames = {}
        self.cursor = None
        self.wait = self.PREFILL
        self.missing = 0

    def put(self, number, payload):
        # Unwrap around the next playout point, including reorder at startup.
        base = self.cursor if self.cursor is not None else next(iter(self.frames), number)
        seq = base + ((number - base + (1 << 31)) & _MASK) - (1 << 31)
        if self.cursor is not None and seq < self.cursor:
            return
        if self.frames and seq <= max(self.frames) - self.WINDOW:
            return
        oldest = self.cursor if self.cursor is not None else min(self.frames, default=seq)
        if seq >= oldest + self.WINDOW:
            # Bounded catch-up after a discontinuity. Never replay a long backlog.
            self.frames.clear()
            self.cursor = seq
            self.wait = self.PREFILL
        self.frames.setdefault(seq, payload)

    def pop(self):
        if self.wait is not None:
            if not self.frames:
                return b""
            if self.wait and len(self.frames) < self.PREFILL:
                self.wait -= 1
                return b""
            self.cursor = min(self.frames)
            self.wait = None
            self.missing = 0
        data = self.frames.pop(self.cursor, None)
        self.cursor += 1
        if data is not None:
            self.missing = 0
            return data
        self.missing += 1
        if self.missing >= self.PLC and not self.frames:
            self.wait = self.PREFILL
        return None if self.missing <= self.PLC else b""


class Voice:
    """One answered call. Callbacks run on workers and must return promptly."""

    def __init__(self, on_packet, on_error):
        self._on_packet, self._on_error = on_packet, on_error
        self._lock = threading.Condition()
        self._stopped = threading.Event()
        self._workers = []
        self._jitter = _Jitter()
        self._outgoing = deque(maxlen=4)
        self._delivering = None
        self._muted = False
        self._epoch = 0

    def start(self):
        with self._lock:
            if self._workers or self._stopped.is_set():
                return
            for action in (self._play, self._capture, self._send):
                worker = threading.Thread(target=self._run, args=(action,), daemon=True)
                worker.start()
                self._workers.append(worker)

    def receive(self, packet):
        if not isinstance(packet, bytes) or not _HEADER.size < len(packet) <= _MAX_PACKET:
            return
        version, number = _HEADER.unpack_from(packet)
        if version != _VERSION:
            return
        with self._lock:
            if self._workers and not self._stopped.is_set():
                self._jitter.put(number, packet[_HEADER.size:])

    def mute(self, muted):
        with self._lock:
            if self._muted != muted:
                self._muted = muted
                self._epoch += 1
                self._outgoing.clear()
                # Let an in-flight callback finish before the UI clears its own
                # mailbox. Never block the controls behind a stalled transport.
                if self._delivering is not threading.current_thread():
                    self._lock.wait_for(lambda: self._delivering is None, timeout=0.02)

    def _shutdown(self):
        with self._lock:
            if self._stopped.is_set():
                return False
            self._stopped.set()
            self._jitter.frames.clear()
            self._outgoing.clear()
            self._lock.notify_all()
            return True

    def stop(self):
        self._shutdown()
        deadline = time.monotonic() + 0.1
        for worker in self._workers:
            if worker is not threading.current_thread():
                worker.join(max(0, deadline - time.monotonic()))

    def _run(self, action):
        try:
            if not self._stopped.is_set():
                action()
        except Exception:
            if self._shutdown():
                self._on_error("Voice audio unavailable")

    def _stream(self, capture):
        return _stream(capture, self._stopped)

    def _capture(self):
        seq, previous = 0, 0
        silence = _Frame()
        with _encoder() as encode, self._stream(True) as read:
            while not self._stopped.is_set():
                with self._lock:
                    epoch, muted = self._epoch, self._muted
                changed = epoch != previous
                frame = _Frame()
                if not read(frame, flush=changed and not muted):
                    break
                payload = encode(silence if muted else frame, reset=changed)
                previous = epoch
                with self._lock:
                    if epoch != self._epoch or self._stopped.is_set():
                        continue  # Discard a frame that crossed a control change.
                    self._outgoing.append(_HEADER.pack(_VERSION, seq) + payload)
                    self._lock.notify_all()
                seq = (seq + 1) & _MASK

    def _send(self):
        while True:
            with self._lock:
                self._lock.wait_for(lambda: self._outgoing or self._stopped.is_set())
                if self._stopped.is_set():
                    return
                packet = self._outgoing.popleft()
                self._delivering = threading.current_thread()
            try:
                self._on_packet(packet)
            finally:
                with self._lock:
                    self._delivering = None
                    self._lock.notify_all()

    def _play(self):
        with _decoder() as decode, self._stream(False) as write:
            while not self._stopped.is_set():
                with self._lock:
                    payload = self._jitter.pop()
                if not write(decode(payload)):
                    break
