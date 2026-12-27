#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Delay or drop QEMU stream frames between two private UNIX sockets."""

import argparse
from collections import deque
import json
import os
from pathlib import Path
from select import select
import signal
import socket
import stat
import struct
import sys
import tempfile
import time

# net/stream_data.c sends a network-order uint32 length and the raw frame.
# The receiver in net/net.c uses NET_BUFSIZE from include/net/net.h.
HEADER = struct.Struct("!I")
MAX_FRAME = 65536 + 4096
MAX_BYTES = 1024 * 1024
MAX_FRAMES = 1024
POLL = 0.025
INTERVAL = 0.25
FIRST = Path("calls.sock")
SECOND = Path("wire.sock")
FLAG = Path("wire.off")
REPORT = Path("wire.json")


def values(text, maximum):
    parts = text.split(",")
    if len(parts) not in (1, 2) or any(
        not s.isascii() or not s.isdecimal() or len(s) > 7 or int(s) > maximum
        for s in parts
    ):
        raise argparse.ArgumentTypeError(
            f"expected one or two integers in 0..{maximum}"
        )
    return int(parts[0]), int(parts[-1])


def private(path, kind):
    info = path.lstat()
    if (
        not kind(info.st_mode)
        or info.st_uid != os.geteuid()
        or info.st_mode & 0o077
        or (not stat.S_ISDIR(info.st_mode) and info.st_nlink != 1)
    ):
        raise ValueError(f"expected private {path}")
    return info


def blackout():
    try:
        private(FLAG, stat.S_ISREG)
    except FileNotFoundError:
        return False
    return True


class Report:
    """Publish only counters. Do not follow links or replace a previous run."""

    def __init__(self):
        self.identity = None

    def publish(self, data):
        with tempfile.NamedTemporaryFile(
            dir=".", prefix=".wire-", mode="w", delete=False
        ) as f:
            temp = Path(f.name)
            info = os.fstat(f.fileno())
            try:
                json.dump(data, f, sort_keys=True)
                f.write("\n")
                f.flush()
                if self.identity is None:
                    os.link(temp, REPORT)  # atomic first publish with no overwrite
                else:
                    if not os.path.samestat(
                        self.identity, private(REPORT, stat.S_ISREG)
                    ):
                        raise ValueError("wire.json changed")
                    os.replace(temp, REPORT)
                self.identity = info
            finally:
                temp.unlink(missing_ok=True)


class Flow:
    """One direction with bounded reassembly, FIFO delay and partial writes."""

    def __init__(self, delay_ms, loss_every):
        self.delay_ms = delay_ms
        self.loss_every = loss_every
        self.input = bytearray()
        self.cut_partial = False
        self.queue = deque()
        self.size = self.offset = 0
        self.received = self.forwarded = self.forwarded_bytes = 0
        self.lost = self.blackout = self.overflow = 0

    def stats(self):
        return dict(
            delay_ms=self.delay_ms,
            loss_every=self.loss_every,
            received=self.received,
            forwarded=self.forwarded,
            forwarded_bytes=self.forwarded_bytes,
            lost=self.lost,
            blackout=self.blackout,
            overflow=self.overflow,
            queued=len(self.queue),
        )

    def cut(self):
        self.cut_partial = bool(self.input)
        # A prefix already at the receiving socket cannot be retracted. Freeze
        # the remainder until recovery, or the next frame would be misaligned.
        while len(self.queue) > int(bool(self.offset)):
            _, frame = self.queue.pop()
            self.size -= len(frame)
            self.blackout += 1

    def feed(self, chunk, now, off):
        self.input.extend(chunk)
        start = 0
        while len(self.input) - start >= HEADER.size:
            length = HEADER.unpack_from(self.input, start)[0]
            if not 1 <= length <= MAX_FRAME:
                raise ValueError("invalid QEMU frame length")
            end = start + HEADER.size + length
            if end > len(self.input):
                break
            self.received += 1
            if off or self.cut_partial:
                self.blackout += 1
            elif self.loss_every and self.received % self.loss_every == 0:
                self.lost += 1
            elif len(self.queue) >= MAX_FRAMES or self.size + end - start > MAX_BYTES:
                self.overflow += 1
            else:
                frame = bytes(self.input[start:end])
                self.queue.append((now + self.delay_ms / 1000, frame))
                self.size += len(frame)
            self.cut_partial = False
            start = end
        del self.input[:start]
        if off and self.input:
            self.cut_partial = True

    def write(self, dest, now):
        # Bound each turn so a busy direction cannot starve the reverse path.
        for _ in range(32):
            if not self.queue or self.queue[0][0] > now:
                return
            frame = self.queue[0][1]
            try:
                n = dest.send(memoryview(frame)[self.offset :])
            except BlockingIOError:
                return
            if n == 0:
                raise ConnectionResetError
            self.offset += n
            if self.offset < len(frame):
                return
            self.queue.popleft()
            self.size -= len(frame)
            self.offset = 0
            self.forwarded += 1
            self.forwarded_bytes += len(frame) - HEADER.size


class Wire:
    def __init__(self, delays, losses):
        self.flows = tuple(Flow(d, n) for d, n in zip(delays, losses))
        self.report = Report()
        self.stopping = self.off = False

    def stop(self, *_):
        self.stopping = True

    def publish(self, state):
        a, b = self.flows
        self.report.publish(
            dict(
                state=state,
                blackout=self.off,
                one_to_two=a.stats(),
                two_to_one=b.stats(),
            )
        )

    def bridge(self, one, two):
        one.setblocking(False)
        two.setblocking(False)
        links = ((one, two, self.flows[0]), (two, one, self.flows[1]))
        next_report = 0
        while not self.stopping:
            now = time.monotonic()
            timeout = POLL
            writable = []
            for _, dest, flow in links:
                if flow.queue and not self.off:
                    due = flow.queue[0][0] - now
                    if due <= 0:
                        writable.append(dest)
                    else:
                        timeout = min(timeout, due)
            reads, writes, _ = select([one, two], writable, [], timeout)
            off = blackout()
            if off != self.off:
                self.off = off
                if off:
                    for flow in self.flows:
                        flow.cut()
                next_report = 0
            now = time.monotonic()
            for src, dest, flow in links:
                if not off and dest in writes:
                    flow.write(dest, now)
                if src in reads:
                    try:
                        chunk = src.recv(65536)
                    except BlockingIOError:
                        continue
                    if not chunk:
                        if flow.input:
                            raise ValueError("truncated QEMU frame")
                        return
                    flow.feed(chunk, time.monotonic(), off)
            if now >= next_report:
                self.publish("active")
                next_report = now + INTERVAL

    def run(self):
        private(Path("."), stat.S_ISDIR)
        private(FIRST, stat.S_ISSOCK)
        if any(os.path.lexists(p) for p in (SECOND, FLAG, REPORT)):
            raise ValueError("expected a fresh private wire directory")
        with (
            socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as one,
            socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener,
        ):
            one.settimeout(3)
            one.connect(str(FIRST))
            self.publish("waiting")
            listener.bind(str(SECOND))
            created = private(SECOND, stat.S_ISSOCK)
            try:
                listener.listen(1)
                listener.settimeout(0.1)
                while not self.stopping:
                    try:
                        two, _ = listener.accept()
                    except TimeoutError:
                        # Guest one can shut down while guest two is starting.
                        if select([one], [], [], 0)[0] and not one.recv(
                            1, socket.MSG_PEEK
                        ):
                            break
                        continue
                    with two:
                        listener.close()
                        self.bridge(one, two)
                    break
            except (BrokenPipeError, ConnectionResetError):
                pass
            except (OSError, ValueError):
                self.publish("error")
                raise
            finally:
                if os.path.lexists(SECOND) and os.path.samestat(
                    SECOND.lstat(), created
                ):
                    SECOND.unlink()
            self.publish("stopped")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument(
        "--delay-ms",
        type=lambda s: values(s, 5000),
        default="0",
        metavar="MS[,MS]",
        help="one-way delay from 0 to 5000 ms, optionally one→two and two→one",
    )
    parser.add_argument(
        "--loss-every",
        type=lambda s: values(s, 1000000),
        default="0",
        metavar="N[,N]",
        help="drop each Nth frame per direction (zero disables drops)",
    )
    args = parser.parse_args()
    os.umask(0o077)
    wire = Wire(args.delay_ms, args.loss_every)
    signal.signal(signal.SIGTERM, wire.stop)
    signal.signal(signal.SIGINT, wire.stop)
    try:
        wire.run()
    except (OSError, ValueError) as error:
        print(f"Virtual wire stopped: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
