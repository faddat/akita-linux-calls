# SPDX-License-Identifier: GPL-2.0-only
"""Voice Lab PCM adapter for the isolated two-controller QEMU test only.

BlueALSA 4.3.1 HFP-AG, CVSD, mono S16LE. Never pick a default device,
negotiate a codec, or start a service. Only the worker can own PCM handles.
"""

from collections import deque
from contextlib import ExitStack
import fcntl
import os
import re
import stat
import struct
import termios
import threading
import time

from voice_lab import FRAME_AGE_NS, FRAME_BYTES, fresh


_PCM = "org.bluealsa.PCM1"
_ADAPTER = "/org/bluez/hci0"
_NARROW = struct.Struct("<160h")  # 20 ms at 8 kHz.
_WIDE = struct.Struct("<320h")  # 20 ms at 16 kHz.
_SECOND = 1_000_000_000


def _require(ok):
    if not ok:
        raise OSError("Virtual HFP audio unavailable")


def _upsample(data):
    # Hold each sample for two ticks. Together with the pairwise low-pass
    # below this exactly round trips every possible narrowband test sample.
    return _WIDE.pack(*(x for x in _NARROW.unpack(data) for _ in range(2)))


def _downsample(data):
    samples = _WIDE.unpack(data)
    return _NARROW.pack(*((a + b) // 2 for a, b in zip(samples[::2], samples[1::2])))


def _owner(bus, name):
    owner = bus.call_blocking(
        "org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
        "GetNameOwner", "s", (name,), timeout=0.5,
    )
    _require(owner.startswith(":"))
    return owner


class _Route:
    """Pin service owners, adapter, remote device and connection sequence."""

    def __init__(self, bus, headset):
        self.bus = bus
        self.headset = headset
        device = "dev_" + headset.hf.replace(":", "_")
        self.device = _ADAPTER + "/" + device
        self.base = "/org/bluealsa/hci0/" + device + "/hfpag/"
        self.bluez = _owner(bus, "org.bluez")
        self.bluealsa = _owner(bus, "org.bluealsa")
        self.sequence = None

    def _properties(self, path, interface):
        return self.bus.call_blocking(
            self.bluez, path, "org.freedesktop.DBus.Properties",
            "GetAll", "s", (interface,), timeout=0.5,
        )

    def check(self, *, running=False):
        self.headset.check_permission()
        _require(_owner(self.bus, "org.bluez") == self.bluez)
        _require(_owner(self.bus, "org.bluealsa") == self.bluealsa)
        adapter = self._properties(_ADAPTER, "org.bluez.Adapter1")
        device = self._properties(self.device, "org.bluez.Device1")
        _require(adapter["Address"] == self.headset.ag)
        _require(device["Address"] == self.headset.hf and device["Adapter"] == _ADAPTER)
        _require(device["Connected"] == 1)
        objects = self.bus.call_blocking(
            self.bluealsa, "/org/bluealsa", "org.freedesktop.DBus.ObjectManager",
            "GetManagedObjects", "", (), timeout=0.5,
        )
        streams = {path: props[_PCM] for path, props in objects.items() if _PCM in props}
        _require(set(streams) == {self.base + "source", self.base + "sink"})
        for mode in ("source", "sink"):
            pcm = streams[self.base + mode]
            _require(pcm["Device"] == self.device and pcm["Mode"] == mode)
            _require(pcm["Transport"] == "HFP-AG" and pcm["Codec"] == "CVSD")
            _require(pcm["Format"] == 0x8210 and pcm["Channels"] == 1 and pcm["Sampling"] == 8000)
            _require(not running or pcm["Running"] == 1)
            sequence = pcm["Sequence"]
            _require(isinstance(sequence, int) and not isinstance(sequence, bool) and 0 <= sequence < 2**32)
            if self.sequence is None:
                self.sequence = sequence
            _require(sequence == self.sequence)

    def open(self, stack, mode):
        # Per org.bluealsa.PCM1.Open, the second FD is a control socket.
        # Keep it open for the stream lifetime. No controller commands needed.
        stream, control = self.bus.call_blocking(
            self.bluealsa, self.base + mode, _PCM, "Open", "", (), timeout=2.0,
        )
        data = stream.take()
        stack.callback(os.close, data)
        controller = control.take()
        stack.callback(os.close, controller)
        _require(stat.S_ISFIFO(os.fstat(data).st_mode) and stat.S_ISSOCK(os.fstat(controller).st_mode))
        access = os.O_RDONLY if mode == "source" else os.O_WRONLY
        _require(fcntl.fcntl(data, fcntl.F_GETFL) & os.O_ACCMODE == access)
        os.set_inheritable(data, False)
        os.set_inheritable(controller, False)
        os.set_blocking(data, False)
        return data


class Headset:
    consent = "Call or Answer allows synthetic HFP test audio once both people agree."

    def __init__(self, hf, ag):
        for address in (hf, ag):
            _require(isinstance(address, str) and re.fullmatch(r"(?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}", address))
        self.hf, self.ag = hf.upper(), ag.upper()
        _require(self.hf != self.ag)

    def check_permission(self):
        try:
            from lab_guard import isolated_pair

            _require(isolated_pair(self.hf, self.ag) is True)
        except Exception:
            raise OSError("Isolated HFP pair required") from None

    def __call__(self):
        return Audio(self)


class Audio:
    """Single-use adapter. One latest capture, at most three pending writes."""

    def __init__(self, headset):
        self.headset = headset
        self._lock = threading.Lock()
        self._stopped = threading.Event()
        self._worker = threading.Thread(target=self._run, daemon=True)
        self._heartbeat = time.monotonic_ns()
        self._playback = deque(maxlen=3)
        self._muted = False
        self._recorded = self.capture_ns = None
        self._partial = b""
        self._flush = True
        self._last_read = None

    def start(self):
        _require(not self._stopped.is_set())
        self._worker.start()

    def _discard(self):
        self._recorded = self.capture_ns = None
        self._partial = b""
        self._flush = True

    def _close(self):
        self._stopped.set()
        self._discard()
        self._playback.clear()

    def stop(self):
        with self._lock:
            self._close()
        if self._worker.is_alive():
            self._worker.join(timeout=0.075)

    def mute(self, muted):
        with self._lock:
            _require(type(muted) is bool and not self._stopped.is_set())
            self._muted = muted
            self._discard()

    def _alive(self):
        now = time.monotonic_ns()
        if now - self._heartbeat >= _SECOND:
            self._close()
        _require(not self._stopped.is_set())
        return now

    def receive(self, pcm):
        self.receive_before(pcm, time.monotonic_ns() + FRAME_AGE_NS)

    def receive_before(self, pcm, expires_ns):
        with self._lock:
            now = self._alive()
            _require(isinstance(pcm, bytes) and len(pcm) == FRAME_BYTES)
            if fresh(expires_ns, now):
                self._playback.append((min(expires_ns, now + FRAME_AGE_NS), _downsample(pcm)))

    def capture(self):
        with self._lock:
            self._heartbeat = self._alive()
            frame, self._recorded = self._recorded, None
            if frame and not self._muted and 0 <= self._heartbeat - frame[0] < FRAME_AGE_NS:
                self.capture_ns = frame[0]
                return frame[1]

    def _read(self, source, now):
        # On startup, mute and resume, discard through the first empty pipe.
        # Do not let a partial frame or a delayed worker leak old samples.
        if self._last_read is not None and now - self._last_read >= FRAME_AGE_NS:
            self._discard()
        for _ in range(4):
            try:
                data = os.read(source, 4096)
            except BlockingIOError:
                self._flush = self._muted
                return
            _require(data and len(data) % 2 == 0)
            self._last_read = now
            if self._muted or self._flush:
                continue
            if len(data) + len(self._partial) >= 3 * _NARROW.size:
                self._discard()
                continue
            # Conservatively date the first sample, not the final read.
            start = now - len(data) * (_SECOND // 16000)
            if self._partial:
                start = min(self._since, start)
            self._partial += data
            while len(self._partial) >= _NARROW.size:
                self._recorded = start, _upsample(self._partial[:_NARROW.size])
                self._partial = self._partial[_NARROW.size:]
                start += 20_000_000
            self._since = start
        # A continuously full pipe cannot provide a trustworthy timestamp.
        self._discard()

    def _write(self, sink):
        while self._playback:
            expires, data = self._playback[0]
            if not fresh(expires, time.monotonic_ns()):
                self._playback.popleft()
                continue
            # Also cap queued PCM inside the Linux pipe. The packet fits
            # PIPE_BUF, so EAGAIN cannot have accepted a partial frame.
            queued, = struct.unpack("i", fcntl.ioctl(sink, termios.FIONREAD, bytes(4)))
            if queued > 2 * _NARROW.size:
                return
            if not fresh(expires, self._alive()):
                continue
            try:
                count = os.write(sink, data)
            except BlockingIOError:
                return
            _require(count == len(data))
            self._playback.popleft()
            return

    def _run(self):
        try:
            self.headset.check_permission()
            import dbus

            with ExitStack() as stack:
                bus = dbus.SystemBus(private=True)
                stack.callback(bus.close)
                route = _Route(bus, self.headset)
                route.check()
                with self._lock:
                    self._alive()
                sink = route.open(stack, "sink")
                route.check()
                with self._lock:
                    self._alive()
                source = route.open(stack, "source")
                route.check(running=True)
                self._last_read = time.monotonic_ns()
                next_check = self._last_read + _SECOND // 2
                while not self._stopped.wait(0.003):
                    if time.monotonic_ns() >= next_check:
                        route.check(running=True)
                        next_check = time.monotonic_ns() + _SECOND // 2
                    with self._lock:
                        now = self._alive()
                        _require(now - self._last_read < _SECOND)
                        self._read(source, now)
                        self._write(sink)
        except Exception:
            # The next capture reports a generic failure. Do not log IDs or PCM.
            pass
        finally:
            with self._lock:
                self._close()
