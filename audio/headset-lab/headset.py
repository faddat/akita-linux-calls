# SPDX-License-Identifier: GPL-2.0-only
"""Synthetic HFP hands-free endpoint for the isolated two-controller guest."""

from contextlib import ExitStack
import errno
import math
from select import select
import socket
import struct
import threading
import time


_RATE = 8000
_CAPACITY = 2 * _RATE * 2  # Two seconds of mono S16LE.
_SOL_SCO = 17
_SCO_OPTIONS = 1
_CLOSED = {errno.ECONNRESET, errno.ECONNABORTED, errno.EPIPE, errno.ENOTCONN}


def _tone(offset, count):
    """430 Hz repeats every 800 samples. Preserve phase across SCO packets."""
    phase = math.tau * 430 / _RATE
    samples = (round(8192 * math.sin(phase * (offset % 800 + i))) for i in range(count))
    return struct.pack(f"<{count}h", *samples)


def _handshake(control):
    # No optional features, including codec negotiation. Use mandatory CVSD.
    for command, prefix in (
        (b"AT+BRSF=0", b"+BRSF:"),
        (b"AT+CIND=?", b"+CIND:"),
        (b"AT+CIND?", b"+CIND:"),
        (b"AT+CMER=3,0,0,1,0", None),
    ):
        control.settimeout(4)
        control.sendall(command + b"\r")
        deadline = time.monotonic() + 4
        response = bytearray()
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or len(response) >= 1024:
                raise OSError("HFP response missing or too long")
            control.settimeout(remaining)
            block = control.recv(1024 - len(response))
            if not block:
                raise OSError("HFP control closed during setup")
            response.extend(block)
            # RFCOMM is a byte stream. Only parse complete lines.
            lines = [line.strip() for line in response.split(b"\r")[:-1]]
            if b"ERROR" in lines:
                raise OSError("HFP command rejected")
            if b"OK" in lines:
                if prefix and not any(line.startswith(prefix) for line in lines):
                    raise OSError("HFP response missing indicators")
                break
    control.settimeout(0.25)


class Headset:
    """One SLC, possibly several SCO streams. Counts are cumulative samples.

    playback(n) must promptly return n mono S16LE samples at 8 kHz. With no
    callback the headset sends a continuous test tone. No sound devices or
    recordings are involved.
    """

    def __init__(self, hf, ag, playback=None):
        self._hf, self._ag = hf, ag
        self._playback = playback
        self._worker = None
        self._stop = threading.Event()
        self._connected = threading.Event()
        self._failed = threading.Event()
        self._lock = threading.Lock()
        self._recent = bytearray()
        self._sent = self._received = 0

    def __enter__(self):
        from lab_guard import isolated_pair

        if self._worker is not None:
            raise RuntimeError("headset already used")
        if isolated_pair(self._hf, self._ag) is not True:
            raise RuntimeError("expected an isolated virtual pair")
        with ExitStack() as stack:
            # Be ready to accept SCO before the gateway can open a PCM.
            listener = stack.enter_context(
                socket.socket(
                    socket.AF_BLUETOOTH, socket.SOCK_SEQPACKET, socket.BTPROTO_SCO
                )
            )
            listener.bind(self._hf)
            listener.listen(1)
            listener.settimeout(0.25)
            control = stack.enter_context(
                socket.socket(
                    socket.AF_BLUETOOTH, socket.SOCK_STREAM, socket.BTPROTO_RFCOMM
                )
            )
            control.settimeout(8)
            control.bind((self._hf, 0))
            control.connect((self._ag, 13))
            _handshake(control)
            self._worker = threading.Thread(
                target=self._serve, args=(control, listener), daemon=True
            )
            self._worker.start()
            self._stack = stack.pop_all()
        return self

    @property
    def connected(self):
        return self._connected.is_set()

    @property
    def transmitted(self):
        with self._lock:
            return self._sent

    @property
    def received(self):
        with self._lock:
            return self._received

    def check(self):
        if self._failed.is_set() or self._worker is None or not self._worker.is_alive():
            raise OSError("virtual HFP headset unavailable")

    def take(self):
        with self._lock:
            data = bytes(self._recent)
            self._recent.clear()
            return data

    def _ready(self, control, endpoint, timeout):
        readable, _, _ = select([control, endpoint], [], [], timeout)
        # Drain unsolicited indicators. The SLC must outlive every SCO stream.
        if control in readable and not control.recv(1024):
            raise OSError("HFP control closed")
        return endpoint in readable

    def _serve(self, control, listener):
        try:
            while not self._stop.is_set():
                if not self._ready(control, listener, 0.05):
                    continue
                link, peer = listener.accept()
                with link:
                    if peer.upper() != self._ag.upper():
                        raise OSError("unexpected SCO peer")
                    link.settimeout(0.25)
                    try:
                        self._stream(control, link)
                    finally:
                        self._connected.clear()
        except Exception:
            # No exception, address, payload or callback details in the report.
            self._failed.set()

    def _stream(self, control, link):
        raw = link.getsockopt(_SOL_SCO, _SCO_OPTIONS, 2)
        mtu = struct.unpack("=H", raw)[0]
        if not 2 <= mtu <= 254 or mtu % 2:
            raise OSError("invalid CVSD socket MTU")
        samples = mtu // 2
        interval = samples / _RATE
        due = time.monotonic()
        self._connected.set()
        while not self._stop.is_set():
            if self._ready(control, link, max(0, due - time.monotonic())):
                try:
                    data = link.recv(256)
                except OSError as error:
                    if error.errno in _CLOSED:
                        return
                    raise
                if not data:
                    return
                if len(data) > mtu or len(data) % 2:
                    raise OSError("invalid CVSD sample packet")
                with self._lock:
                    self._received += len(data) // 2
                    self._recent.extend(data)
                    del self._recent[:-_CAPACITY]
            if time.monotonic() < due:
                continue
            data = (
                _tone(self.transmitted, samples)
                if self._playback is None
                else self._playback(samples)
            )
            if not isinstance(data, bytes) or len(data) != mtu:
                raise ValueError("invalid test audio")
            if self._stop.is_set():
                return
            try:
                written = link.send(data)
            except OSError as error:
                if error.errno in _CLOSED:
                    return
                raise
            if written != mtu:
                raise OSError("short SCO packet")
            with self._lock:
                self._sent += samples
            # Absolute schedule without a backlog after a slow guest tick.
            due += interval
            now = time.monotonic()
            if due < now:
                due = now + interval

    def __exit__(self, exc_type, exc, traceback):
        self._stop.set()
        self._worker.join(1)
        self._stack.close()
        with self._lock:
            self._recent.clear()
        if exc_type is None and (self._worker.is_alive() or self._failed.is_set()):
            raise OSError("virtual HFP headset failed")
