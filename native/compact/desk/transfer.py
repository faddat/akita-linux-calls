# SPDX-License-Identifier: GPL-2.0-only
"""One app pack per connected, exclusively held stream. No socket setup or file opens.

Both ends must already trust the expected size and SHA-256. The protocol checks
content and compatibility. It provides neither peer authentication nor secrecy.
The caller owns the socket and binary files, including cleanup after a failure.
"""
import hashlib
import math
import re
from select import select
import socket
import time


MIN_SIZE = 1 << 20
MAX_SIZE = 768 << 20
CHUNK = 128 << 10
READY = b"AKITA-DESK/1 READY\n"
VERIFIED = b"AKITA-DESK/1 VERIFIED\n"


class TransferError(ValueError):
    """Single public diagnostic for protocol, timeout and I/O failures."""

    def __init__(self):
        super().__init__("App pack transfer failed")


def _check(ok):
    if not ok:
        raise TransferError()


def _deadline(timeout):
    _check(type(timeout) in (int, float) and math.isfinite(timeout) and timeout > 0)
    return time.monotonic() + timeout


def _begin(size, digest, timeout):
    _check(type(size) is int and MIN_SIZE <= size <= MAX_SIZE)
    _check(type(digest) is str and re.fullmatch("[0-9a-f]{64}", digest))
    return _deadline(timeout), f"AKITA-DESK/1 {size:09d} {digest}\n".encode("ascii")


def _left(end):
    remaining = end - time.monotonic()
    _check(remaining > 0)
    return remaining


def _io(conn, end, *, read=None, write=None):
    # Wait against the original deadline even for a blocking socket. Per-call
    # nonblocking flags preserve the caller's socket mode and timeout.
    readers, writers = ([conn], []) if read is not None else ([], [conn])
    while True:
        try:
            ready, writable, _ = select(readers, writers, [], _left(end))
            _check(ready or writable)
            _left(end)
            if read is not None:
                return conn.recv(read, socket.MSG_DONTWAIT)
            return conn.send(write, socket.MSG_DONTWAIT)
        except (BlockingIOError, InterruptedError):
            continue


def _exact(read, length, end):
    data = bytearray()
    while len(data) < length:
        _left(end)
        part = read(length - len(data))
        _check(isinstance(part, bytes) and 0 < len(part) <= length - len(data))
        data.extend(part)
    _left(end)
    return data


def _write(write, data, end):
    view = memoryview(data)
    while view:
        _left(end)
        count = write(view)
        _check(type(count) is int and 0 < count <= len(view))
        view = view[count:]


def _body(read, write, size, digest, end):
    actual = hashlib.sha256()
    part = _exact(read, 4, end)
    _check(part == b"hsqs")
    while True:
        actual.update(part)
        if write is not None:
            _write(write, part, end)
        size -= len(part)
        if not size:
            break
        part = _exact(read, min(CHUNK, size), end)
    _check(read(1) == b"" and actual.hexdigest() == digest)
    _left(end)


def _empty(out):
    out.truncate(0)
    out.seek(0)
    out.flush()


def _receipt(conn, end):
    _write(lambda data: _io(conn, end, write=data), VERIFIED, end)
    conn.shutdown(socket.SHUT_WR)
    _left(end)


def receipt(conn, *, timeout=5) -> None:
    """Finish a deferred transfer only after the caller accepts the verified pack."""
    try:
        _receipt(conn, _deadline(timeout))
    except Exception:
        raise TransferError() from None


def receive(conn, out, size: int, sha256: str, *, timeout=180, acknowledge=True) -> None:
    """Receive into disposable, seekable, truncatable storage. Success rewinds it.

    The output is cleared on entry and on failure. The caller must discard
    the temporary file if the storage itself cannot be truncated. With
    acknowledge=False, leave the write half open for a later receipt(conn).
    """
    done = False
    try:
        try:
            end, hello = _begin(size, sha256, timeout)
            _check(type(acknowledge) is bool)
            _empty(out)

            def read(n):
                return _io(conn, end, read=n)

            def write(data):
                return _io(conn, end, write=data)

            _check(_exact(read, len(hello), end) == hello)
            _write(write, READY, end)
            _body(read, out.write, size, sha256, end)
            out.flush()
            out.seek(0)
            _left(end)
            if acknowledge:
                _receipt(conn, end)
            done = True
        finally:
            if not done:
                _empty(out)
    except Exception:
        raise TransferError() from None


def send(conn, source, size: int, sha256: str, *, timeout=180) -> None:
    """Preflight a seekable source, then transmit it and require a complete receipt."""
    try:
        end, hello = _begin(size, sha256, timeout)
        source.seek(0)
        _body(source.read, None, size, sha256, end)
        source.seek(0)

        def read(n):
            return _io(conn, end, read=n)

        def write(data):
            return _io(conn, end, write=data)

        _write(write, hello, end)
        _check(_exact(read, len(READY), end) == READY)
        # An unsolicited receipt or early close must not authorize any body.
        _check(not select([conn], [], [], 0)[0])
        _body(source.read, write, size, sha256, end)
        _check(not select([conn], [], [], 0)[0])
        conn.shutdown(socket.SHUT_WR)
        _check(_exact(read, len(VERIFIED), end) == VERIFIED and read(1) == b"")
        _left(end)
    except Exception:
        raise TransferError() from None
