# SPDX-License-Identifier: GPL-2.0-only
"""Two H4 transports for a private Linux btvirt test guest.

The caller owns btvirt and attaches the two slave paths inside the context.
This module never configures an HCI controller or opens a Bluetooth socket.
"""

from contextlib import ExitStack
import os
from pathlib import Path
from select import select
import socket
import stat
import termios
import threading
import time
import tty


_TX = {1: "tx_cmd", 2: "tx_acl", 3: "tx_sco"}
_RX = {4: "rx_event", 2: "rx_acl", 3: "rx_sco"}
_LIMIT = 4096  # Per direction, including H4 headers.
_STALL = 5.0


def _packet_size(data, kinds):
    """Return zero until the first complete, direction-appropriate packet."""
    if not data:
        return 0
    tag = data[0]
    if tag not in kinds:
        raise ValueError("unexpected H4 packet type")
    # Including the type byte, ACL has a 5-byte header and a little-endian
    # length. Events, commands and SCO use a single final length byte.
    header = 5 if tag == 2 else 3 if tag == 4 else 4
    if len(data) < header:
        return 0
    length = int.from_bytes(data[3:5], "little") if tag == 2 else data[header - 1]
    size = header + length
    if size > _LIMIT:
        raise ValueError("oversized H4 packet")
    return size if len(data) >= size else 0


class _Flow:
    """Reassemble one direction. Backpressure stops reads until a packet drains."""

    def __init__(self, source, target, kinds, counts):
        self.source = source
        self.target = target
        self.kinds = kinds
        self.counts = counts
        self.data = bytearray()
        self.offset = self.size = 0
        self.deadline = None

    def interests(self, reads, writes, now):
        if self.deadline is not None and now >= self.deadline:
            raise TimeoutError("stalled H4 packet")
        if self.size:
            writes.append(self.target)
        else:
            reads.append(self.source)

    def read(self):
        data = os.read(self.source, _LIMIT - len(self.data))
        if not data:
            raise EOFError("closed H4 transport")
        if not self.data:
            self.deadline = time.monotonic() + _STALL
        self.data.extend(data)
        self.size = _packet_size(self.data, self.kinds)

    def write(self, lock):
        # Offer one complete packet to btvirt. A short write may only be
        # followed by the remainder of this same packet.
        n = os.write(self.target, self.data[self.offset : self.size])
        if not n:
            raise EOFError("closed H4 transport")
        self.offset += n
        if self.offset == self.size:
            with lock:
                self.counts[self.kinds[self.data[0]]] += 1
            del self.data[: self.size]
            self.offset = 0
            self.size = _packet_size(self.data, self.kinds)
            self.deadline = time.monotonic() + _STALL if self.data else None


def _private_server(path):
    if not path.is_absolute() or path.name != "bt-server-bredrle":
        raise ValueError("expected an absolute btvirt server path")
    parent = path.parent.lstat()
    info = path.lstat()
    if (
        not stat.S_ISDIR(parent.st_mode)
        or parent.st_mode & 0o077
        or parent.st_uid != os.geteuid()
        or not stat.S_ISSOCK(info.st_mode)
        or info.st_uid != os.geteuid()
        or info.st_nlink != 1
        or path.resolve(strict=True) != path
    ):
        raise ValueError("expected a private btvirt server")
    return info.st_dev, info.st_ino


def _transport(stack, path, counts, flows):
    stream = stack.enter_context(socket.socket(socket.AF_UNIX, socket.SOCK_STREAM))
    stream.settimeout(2.0)
    stream.connect(os.fspath(path))
    stream.setblocking(False)
    master, slave = os.openpty()
    stack.callback(os.close, master)
    stack.callback(os.close, slave)  # Keep open until the caller detaches.
    os.set_blocking(master, False)
    attrs = termios.tcgetattr(slave)
    tty.cfmakeraw(attrs)
    attrs[2] = (attrs[2] | termios.CLOCAL | termios.CREAD) & ~termios.CRTSCTS
    attrs[4] = attrs[5] = termios.B3000000
    termios.tcsetattr(slave, termios.TCSANOW, attrs)
    flows.append(_Flow(master, stream.fileno(), _TX, counts))
    flows.append(_Flow(stream.fileno(), master, _RX, counts))
    return os.ttyname(slave)


class Controllers:
    """Single-use bridge. TX is from the kernel to btvirt, RX is the reverse."""

    def __init__(self, socket_path):
        self._path = Path(socket_path)
        self.slaves = ()
        self._lock = threading.Lock()
        self._counts = tuple(
            dict.fromkeys((*_TX.values(), *_RX.values()), 0) for _ in range(2)
        )
        self._stop = threading.Event()
        self._worker = None
        self._failed = threading.Event()

    def __enter__(self):
        if self._worker is not None:
            raise RuntimeError("H4 bridge already used")
        identity = _private_server(self._path)
        with ExitStack() as stack:
            flows = []
            paths = tuple(
                _transport(stack, self._path, counts, flows) for counts in self._counts
            )
            if _private_server(self._path) != identity:
                raise RuntimeError("btvirt server changed")
            self._worker = threading.Thread(target=self._relay, args=(flows,))
            self._worker.start()
            stack.callback(self._worker.join)
            stack.callback(self._stop.set)
            self._stack = stack.pop_all()
            self.slaves = paths
            return self

    def _relay(self, flows):
        try:
            while not self._stop.is_set():
                reads, writes = [], []
                now = time.monotonic()
                for flow in flows:
                    flow.interests(reads, writes, now)
                readable, writable, _ = select(reads, writes, [], 0.05)
                for flow in flows:
                    try:
                        if flow.source in readable:
                            flow.read()
                        elif flow.target in writable:
                            flow.write(self._lock)
                    except BlockingIOError:
                        continue
        except Exception:
            # No packet data, exceptions or traceback retained in the report.
            self._failed.set()

    def check(self):
        if self._failed.is_set() or not self._worker or not self._worker.is_alive():
            raise RuntimeError("H4 transport unavailable")

    def stats(self):
        """Snapshot of complete writes per controller, including SCO both ways."""
        with self._lock:
            return tuple(counts.copy() for counts in self._counts)

    def __exit__(self, exc_type, exc, traceback):
        self._stack.close()
        self.slaves = ()
        if exc_type is None and self._failed.is_set():
            raise RuntimeError("H4 transport failed")
