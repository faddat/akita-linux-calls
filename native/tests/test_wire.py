# SPDX-License-Identifier: GPL-2.0-only
"""Offline tests with synthetic QEMU records and private UNIX sockets only."""

import argparse
import json
import os
from pathlib import Path
from select import select
import socket
import stat
import subprocess
import sys
import tempfile
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import wire


def frame(body):
    return len(body).to_bytes(4, "big") + body


def read_exact(sock, length):
    data = bytearray()
    while len(data) < length:
        chunk = sock.recv(length - len(data))
        if not chunk:
            raise EOFError("unexpected EOF from wire")
        data.extend(chunk)
    return data


class Writer:
    def __init__(self, *steps):
        self.steps = list(steps)
        self.output = bytearray()

    def send(self, data):
        length = self.steps.pop(0) if self.steps else len(data)
        if length == 0:
            raise BlockingIOError
        piece = data[:length]
        self.output.extend(piece)
        return len(piece)


class FlowTests(unittest.TestCase):
    def test_argument_bounds(self):
        self.assertEqual(wire.values("17", 5000), (17, 17))
        self.assertEqual(wire.values("5000,0", 5000), (5000, 0))
        self.assertEqual(wire.values("1,1000000", 1000000), (1, 1000000))
        for bad in ("", ",", "1,", "-1", "12.5", "1,2,3", "3, 4", "5001", "NaN", "١"):
            with self.subTest(bad=bad), self.assertRaises(argparse.ArgumentTypeError):
                wire.values(bad, 5000)

    def test_fragmentation_coalescing_deadlines_and_short_writes(self):
        a, b, c = map(frame, (b"a" * 60, b"b" * 17, b"c" * 8))
        flow = wire.Flow(125, 3)
        writer = Writer(2, 0, 9)
        flow.feed(a[:1], 1, False)
        flow.feed(a[1:8], 2, False)
        flow.feed(a[8:] + b + c, 3, False)
        self.assertEqual((flow.received, flow.lost), (3, 1))
        flow.write(writer, 3.124)
        self.assertEqual(writer.output, b"")
        for size in (2, 2, 11, len(a + b)):
            flow.write(writer, 3.125)
            self.assertEqual(writer.output, (a + b)[:size])
        self.assertEqual((flow.forwarded, flow.size, flow.offset), (2, 0, 0))
        self.assertEqual(flow.forwarded_bytes, 77)

    def test_cut_preserves_framing_and_drops_split_input(self):
        a, b, c, d = map(frame, (b"first", b"queued", b"cut", b"recovered"))
        flow = wire.Flow(0, 0)
        out = Writer(3)
        flow.feed(a + b + c[:2], 0, False)
        flow.write(out, 0)
        flow.cut()
        flow.feed(c[2:] + d, 2, False)
        flow.write(out, 2)
        self.assertEqual(out.output, a + d)
        self.assertEqual(flow.blackout, 2)
        flow.feed(c[:5], 3, True)
        flow.feed(c[5:] + d, 4, False)
        flow.write(out, 4)
        self.assertEqual(out.output, a + d + d)
        self.assertEqual(flow.blackout, 3)
        self.assertEqual(flow.size, 0)

    def test_queue_limit_by_count_and_by_bytes(self):
        for size in (8, wire.MAX_FRAME):
            with self.subTest(size=size):
                packet = frame(bytes(size))
                limit = min(wire.MAX_FRAMES, wire.MAX_BYTES // len(packet))
                flow = wire.Flow(5000, 0)
                for _ in range(limit + 3):
                    flow.feed(packet, 0, False)
                self.assertEqual((len(flow.queue), flow.overflow), (limit, 3))
                self.assertLessEqual(flow.size, wire.MAX_BYTES)
                flow.cut()
                self.assertEqual((flow.blackout, flow.size), (limit, 0))

    def test_invalid_lengths_rejected_immediately(self):
        for length in (0, wire.MAX_FRAME + 1, 0xFFFFFFFF):
            with self.subTest(length=length), self.assertRaises(ValueError):
                wire.Flow(0, 0).feed(length.to_bytes(4, "big"), 0, False)


class WireTests(unittest.TestCase):
    def setUp(self):
        # Short paths keep UNIX socket names below the macOS limit.
        root = tempfile.TemporaryDirectory(dir="/tmp")
        self.addCleanup(root.cleanup)
        self.folder = Path(root.name)
        self.calls = self.folder / "calls.sock"
        self.sock = self.folder / "wire.sock"
        self.report = self.folder / "wire.json"
        self.flag = self.folder / "wire.off"
        self.cmd = [sys.executable, "-B", str(Path(wire.__file__).resolve())]
        self.listener = self.new_socket()
        self.listener.bind(str(self.calls))
        self.calls.chmod(0o700)
        self.listener.listen(1)

    def new_socket(self):
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.addCleanup(s.close)
        s.settimeout(3)
        return s

    def start(self, *args, connect=True):
        self.proc = subprocess.Popen(
            [*self.cmd, *args],
            cwd=self.folder,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        self.addCleanup(self.cleanup_wire)
        self.one, _ = self.listener.accept()
        self.addCleanup(self.one.close)
        self.one.settimeout(3)
        self.until(lambda: self.sock.is_socket())
        self.assertEqual(stat.S_IMODE(self.sock.lstat().st_mode) & 0o077, 0)
        self.assertEqual(stat.S_IMODE(self.report.lstat().st_mode), 0o600)
        if connect:
            self.two = self.new_socket()
            self.two.connect(str(self.sock))
            self.until(lambda: self.stats()["state"] == "active")

    def cleanup_wire(self):
        if self.proc.poll() is None:
            self.proc.terminate()
        self.proc.communicate(timeout=3)

    def stats(self):
        return json.loads(self.report.read_text())

    def until(self, condition):
        end = time.monotonic() + 3
        while not condition():
            self.assertIsNone(self.proc.poll(), "wire exited early")
            self.assertLess(time.monotonic(), end, "timed out waiting for wire")
            time.sleep(0.01)

    def ended(self, code=0):
        out, err = self.proc.communicate(timeout=3)
        self.assertEqual(self.proc.returncode, code, err)
        self.assertEqual(out, b"")
        if code == 0:
            self.assertEqual(err, b"")
        self.assertFalse(os.path.lexists(self.sock))
        self.assertFalse(list(self.folder.glob(".wire-*")))
        self.assertEqual(self.stats()["state"], "error" if code else "stopped")

    def rejected(self):
        result = subprocess.run(
            self.cmd, cwd=self.folder, capture_output=True, timeout=3, input=b""
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, b"")
        self.assertFalse(select([self.listener], [], [], 0)[0])

    def test_asymmetric_loss_delay_eof_and_aggregate_only(self):
        self.start("--delay-ms", "90,0", "--loss-every", "2,3")
        records = [frame(b"private-frame" + bytes([i])) for i in range(4)]
        start = time.monotonic()
        self.one.sendall(b"".join(records))
        self.two.sendall(b"".join(records))
        forward = records[0] + records[2]
        reverse = records[0] + records[1] + records[3]
        self.assertEqual(read_exact(self.two, len(forward)), forward)
        self.assertGreaterEqual(time.monotonic() - start, 0.085)
        self.assertEqual(read_exact(self.one, len(reverse)), reverse)
        self.one.close()
        self.ended()
        stats = self.stats()
        for side, count in (("one_to_two", 2), ("two_to_one", 3)):
            self.assertEqual(stats[side]["received"], 4)
            self.assertEqual(stats[side]["forwarded"], count)
            self.assertEqual(stats[side]["lost"], 4 - count)
            self.assertEqual(stats[side]["forwarded_bytes"], 14 * count)
        self.assertNotIn("private-frame", self.report.read_text())
        self.assertEqual(set(self.folder.iterdir()), {self.calls, self.report})

    def test_blackout_flushes_queued_frames_and_resumes(self):
        self.start("--delay-ms", "1500,0")
        record = frame(bytes(64))
        self.one.sendall(record)
        self.until(lambda: self.stats()["one_to_two"]["queued"] == 1)
        self.flag.touch(mode=0o600)
        self.until(lambda: self.stats()["blackout"])
        self.one.sendall(record)
        self.two.sendall(record)
        self.until(lambda: self.stats()["two_to_one"]["blackout"] == 1)
        self.until(lambda: self.stats()["one_to_two"]["blackout"] == 2)
        self.assertEqual(self.stats()["one_to_two"]["queued"], 0)
        self.assertFalse(select([self.one, self.two], [], [], 0)[0])
        self.flag.unlink()
        self.until(lambda: not self.stats()["blackout"])
        self.two.sendall(record)
        self.assertEqual(read_exact(self.one, len(record)), record)
        self.proc.terminate()
        self.ended()

    def test_termination_while_waiting_and_rejection_of_prior_report(self):
        self.start(connect=False)
        self.assertEqual(self.stats()["state"], "waiting")
        self.proc.terminate()
        self.ended()
        original = self.report.read_bytes()
        self.rejected()
        self.assertEqual(self.report.read_bytes(), original)

    def test_first_guest_eof_while_waiting(self):
        self.start(connect=False)
        self.one.close()
        self.ended()

    def test_replacement_socket_path_is_preserved(self):
        self.start()
        self.sock.unlink()
        self.sock.write_bytes(b"other")
        self.proc.terminate()
        self.proc.communicate(timeout=3)
        self.assertEqual(self.proc.returncode, 0)
        self.assertEqual(self.sock.read_bytes(), b"other")

    def test_truncated_stream_is_an_error(self):
        self.start()
        self.two.sendall(frame(b"private-frame")[:-1])
        self.two.shutdown(socket.SHUT_WR)
        self.ended(1)

    def test_refuse_stale_and_linked_paths_without_overwriting(self):
        for path in (self.sock, self.report, self.flag):
            with self.subTest(path=path):
                path.write_bytes(b"previous")
                self.rejected()
                self.assertEqual(path.read_bytes(), b"previous")
                path.unlink()
                path.symlink_to("missing-target")
                self.rejected()
                self.assertTrue(path.is_symlink())
                path.unlink()
        self.calls.rename(self.folder / "elsewhere")
        self.calls.symlink_to("elsewhere")
        self.rejected()

    def test_private_directory_and_socket_required(self):
        self.folder.chmod(0o750)
        self.rejected()
        self.folder.chmod(0o700)
        self.calls.chmod(0o755)
        self.rejected()

    def test_replaced_report_is_never_overwritten(self):
        self.start()
        other = self.folder / "other"
        other.write_bytes(b"untouched")
        self.report.unlink()
        self.report.symlink_to(other)
        self.proc.communicate(timeout=3)
        self.assertEqual(self.proc.returncode, 1)
        self.assertTrue(self.report.is_symlink())
        self.assertEqual(other.read_bytes(), b"untouched")
        self.assertFalse(self.sock.exists())

    def test_unsafe_blackout_flag_fails_closed(self):
        self.start()
        self.flag.symlink_to(self.report)
        self.ended(1)
        self.assertTrue(self.flag.is_symlink())
