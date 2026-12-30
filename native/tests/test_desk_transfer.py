# SPDX-License-Identifier: GPL-2.0-only
"""Synthetic file objects and local socket pairs only. No TCP listeners."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
import io
from pathlib import Path
from select import select
import socket
from types import SimpleNamespace
import unittest
from unittest.mock import patch


spec = spec_from_file_location("desk_transfer", Path(__file__).resolve().parents[1] / "compact/desk/transfer.py")
transfer = module_from_spec(spec)
spec.loader.exec_module(transfer)
PACK = b"hsqs" + bytes(range(256)) * 4096 + b"end"
SIZE = len(PACK)
DIGEST = sha256(PACK).hexdigest()
HELLO = f"AKITA-DESK/1 {SIZE:09d} {DIGEST}\n".encode("ascii")
READY = b"AKITA-DESK/1 READY\n"
RECEIPT = b"AKITA-DESK/1 VERIFIED\n"


def read_exact(sock, n):
    result = bytearray()
    while len(result) < n:
        part = sock.recv(min(65536, n - len(result)))
        if not part:
            raise EOFError
        result.extend(part)
    return bytes(result)


class File(io.BytesIO):
    """Force short file reads and writes and disallow any unbounded reads."""
    def read(self, n):
        if not 0 < n <= 128 << 10:
            raise AssertionError("unbounded read")
        return super().read(min(n, 2701))

    def write(self, data):
        return super().write(data[:1301])


class Stream:
    """Expose only the I/O calls and descriptor, without any setup methods."""
    def __init__(self, sock):
        self.sock = sock
        self.received = self.sent = 0
        self.interrupt = self.busy = True
        self.shutdowns = []

    def fileno(self):
        return self.sock.fileno()

    def recv(self, size, flags):
        if self.interrupt:
            self.interrupt = False
            raise InterruptedError
        if not 0 < size <= 128 << 10 or flags != socket.MSG_DONTWAIT:
            raise AssertionError("unexpected receive")
        data = self.sock.recv(min(size, 1 if self.received < 100 else 2303), flags)
        self.received += len(data)
        return data

    def send(self, data, flags):
        if self.busy:
            self.busy = False
            raise BlockingIOError
        if not 0 < len(data) <= 128 << 10 or flags != socket.MSG_DONTWAIT:
            raise AssertionError("unexpected send")
        count = self.sock.send(data[:1 if self.sent < 100 else 1693], flags)
        self.sent += count
        return count

    def shutdown(self, direction):
        self.shutdowns.append(direction)
        self.sock.shutdown(direction)


class TransferTests(unittest.TestCase):
    def setUp(self):
        self.pool = ThreadPoolExecutor(max_workers=1)
        self.addCleanup(self.pool.shutdown)

    def pair(self):
        a, b = socket.socketpair()
        for sock in (a, b):
            self.addCleanup(sock.close)
            sock.settimeout(3)
        return a, b

    def refused(self, func, *args, **kwargs):
        with self.assertRaises(transfer.TransferError) as raised:
            func(*args, **kwargs)
        self.assertEqual(str(raised.exception), "App pack transfer failed")

    def empty(self, out):
        self.assertFalse(out.closed)
        self.assertEqual((out.tell(), out.getvalue()), (0, b""))

    def test_fragmented_roundtrip_short_files_and_ownership(self):
        left, right = self.pair()
        left.setblocking(False)
        right.setblocking(True)
        a, b = Stream(left), Stream(right)
        source, out = File(PACK), File(b"discard this")
        source.seek(17)
        result = self.pool.submit(transfer.receive, b, out, SIZE, DIGEST, timeout=3)
        self.assertIsNone(transfer.send(a, source, SIZE, DIGEST, timeout=3))
        self.assertIsNone(result.result(4))
        self.assertEqual(out.getvalue(), PACK)
        self.assertEqual(source.tell(), SIZE)
        self.assertEqual(out.tell(), 0)
        self.assertEqual((a.sent, b.received), (SIZE + 88, SIZE + 88))
        self.assertEqual((b.sent, a.received), (len(READY + RECEIPT),) * 2)
        self.assertEqual((left.gettimeout(), right.gettimeout()), (0, None))
        for channel in (a, b):
            self.assertEqual(channel.shutdowns, [socket.SHUT_WR])
            self.assertGreaterEqual(channel.fileno(), 0)

    def test_exact_hello_then_body_then_shutdown_then_receipt(self):
        client, server = self.pair()
        task = self.pool.submit(transfer.send, client, File(PACK), SIZE, DIGEST, timeout=3)
        self.assertEqual(read_exact(server, 88), HELLO)
        self.assertFalse(select([server], [], [], 0.02)[0])
        for octet in READY:
            server.sendall(bytes([octet]))
        self.assertEqual(read_exact(server, SIZE), PACK)
        self.assertEqual(server.recv(1), b"")
        self.assertFalse(task.done())
        server.sendall(RECEIPT)
        server.shutdown(socket.SHUT_WR)
        self.assertIsNone(task.result(4))

    def test_deferred_receipt_on_parent_socket_after_child_exit(self):
        client, server = self.pair()
        out = File()
        task = self.pool.submit(transfer.send, client, File(PACK), SIZE, DIGEST, timeout=3)
        with server.dup() as duplicate:
            child = Stream(duplicate)
            self.assertIsNone(transfer.receive(child, out, SIZE, DIGEST, timeout=3, acknowledge=False))
            self.assertEqual((child.sent, child.shutdowns), (len(READY), []))
        self.assertEqual(out.tell(), 0)
        self.assertEqual(sha256(out.getvalue()).hexdigest(), DIGEST)
        self.assertFalse(task.done())
        parent = Stream(server)
        self.assertIsNone(transfer.receipt(parent))
        self.assertEqual((parent.sent, parent.shutdowns), (len(RECEIPT), [socket.SHUT_WR]))
        self.assertIsNone(task.result(4))

    def test_deferred_options_are_strict(self):
        client, server = self.pair()
        out = File(b"old")
        self.refused(transfer.receive, server, out, SIZE, DIGEST, acknowledge=0)
        self.empty(out)
        self.refused(transfer.receipt, server, timeout=0)
        self.assertFalse(select([client], [], [], 0)[0])

    def test_no_server_affirmation_until_exact_complete_request(self):
        client, server = self.pair()
        out = File()
        task = self.pool.submit(transfer.receive, server, out, SIZE, DIGEST, timeout=3)
        client.sendall(HELLO[:-1])
        self.assertFalse(select([client], [], [], 0.02)[0])
        client.sendall(HELLO[-1:])
        self.assertEqual(read_exact(client, len(READY)), READY)
        client.sendall(PACK)
        self.assertFalse(select([client], [], [], 0.02)[0])
        client.shutdown(socket.SHUT_WR)
        self.assertEqual(read_exact(client, len(RECEIPT)), RECEIPT)
        self.assertEqual(client.recv(1), b"")
        self.assertIsNone(task.result(4))
        self.assertEqual(out.getvalue(), PACK)

    def test_invalid_parameters_never_start_protocol(self):
        client, server = self.pair()
        self.assertEqual((transfer.MIN_SIZE, transfer.MAX_SIZE), (1 << 20, 768 << 20))
        bad = [(n, DIGEST, 1) for n in (0, (1 << 20)-1, (768 << 20)+1, True, float(SIZE), "1048576")]
        bad += [(SIZE, digest, 1) for digest in (None, DIGEST.upper(), DIGEST[:-1], DIGEST + "\n",
                                                 "g"*64, DIGEST.encode(), "０"*64)]
        bad += [(SIZE, DIGEST, t) for t in (0, -1, True, float("inf"), float("nan"), "30")]
        for size, digest, timeout in bad:
            out = File(b"old")
            self.refused(transfer.receive, server, out, size, digest, timeout=timeout)
            self.empty(out)
            self.refused(transfer.send, client, File(PACK), size, digest, timeout=timeout)
        self.assertFalse(select([client, server], [], [], 0)[0])

    def test_receiver_rejects_wrong_request_without_ack(self):
        for hello in (b"", HELLO[:-1], HELLO.replace(b"/1 ", b"/2 "), HELLO.replace(b"001", b"002", 1),
                      HELLO.replace(DIGEST.encode(), b"0"*64), b"X"*88):
            client, server = self.pair()
            out = File(b"old")
            client.sendall(hello)
            client.shutdown(socket.SHUT_WR)
            self.refused(transfer.receive, server, out, SIZE, DIGEST, timeout=1)
            self.empty(out)
            self.assertFalse(select([client], [], [], 0)[0])

    def test_invalid_body_never_keeps_partial_data_or_gets_receipt(self):
        for body in (b"", b"hsq", b"xxxx", PACK[:-1], PACK + b"x", PACK[:-1] + b"X"):
            client, server = self.pair()
            out = File()
            task = self.pool.submit(transfer.receive, server, out, SIZE, DIGEST, timeout=3)
            client.sendall(HELLO)
            self.assertEqual(read_exact(client, len(READY)), READY)
            client.sendall(body)
            client.shutdown(socket.SHUT_WR)
            self.refused(task.result, 4)
            self.empty(out)
            self.assertFalse(select([client], [], [], 0)[0])

    def test_bad_source_never_sends_anything(self):
        client, server = self.pair()
        bad_magic = b"nope" + PACK[4:]
        for data, digest in ((PACK[:-1], DIGEST), (PACK + b"x", DIGEST), (PACK[:-1] + b"X", DIGEST),
                             (bad_magic, sha256(bad_magic).hexdigest())):
            self.refused(transfer.send, client, File(data), SIZE, digest, timeout=1)
        self.assertFalse(select([server], [], [], 0)[0])

    def test_wrong_or_premature_answer_never_gets_the_pack(self):
        for response in (b"", READY[:-1], b"X"*len(READY), READY + RECEIPT, READY + b"x"):
            client, server = self.pair()
            task = self.pool.submit(transfer.send, client, File(PACK), SIZE, DIGEST, timeout=3)
            self.assertEqual(read_exact(server, len(HELLO)), HELLO)
            server.sendall(response)
            server.shutdown(socket.SHUT_WR)
            self.refused(task.result, 4)
            self.assertFalse(select([server], [], [], 0)[0])

    def test_sender_requires_exact_confirmation_and_eof(self):
        for response in (b"", RECEIPT[:-1], READY, RECEIPT + b"x"):
            client, server = self.pair()
            task = self.pool.submit(transfer.send, client, File(PACK), SIZE, DIGEST, timeout=3)
            self.assertEqual(read_exact(server, len(HELLO)), HELLO)
            server.sendall(READY)
            self.assertEqual(read_exact(server, SIZE), PACK)
            self.assertEqual(server.recv(1), b"")
            server.sendall(response)
            server.shutdown(socket.SHUT_WR)
            self.refused(task.result, 4)

    def test_inclusive_size_bounds_without_allocating_a_large_pack(self):
        for size in (1 << 20, 768 << 20):
            client, server = self.pair()
            out = File()
            task = self.pool.submit(transfer.receive, server, out, size, DIGEST, timeout=3)
            client.sendall(f"AKITA-DESK/1 {size:09d} {DIGEST}\n".encode())
            self.assertEqual(read_exact(client, len(READY)), READY)
            client.shutdown(socket.SHUT_WR)
            self.refused(task.result, 4)
            self.empty(out)

    def test_idle_socket_or_missing_body_eof(self):
        client, server = self.pair()
        out = File(b"old")
        self.refused(transfer.receive, server, out, SIZE, DIGEST, timeout=0.03)
        self.empty(out)
        self.refused(transfer.send, client, File(PACK), SIZE, DIGEST, timeout=0.03)
        self.assertEqual(read_exact(server, 88), HELLO)
        client, server = self.pair()
        task = self.pool.submit(transfer.receive, server, out, SIZE, DIGEST, timeout=0.4)
        client.sendall(HELLO)
        self.assertEqual(read_exact(client, len(READY)), READY)
        client.sendall(PACK)
        self.refused(task.result, 2)
        self.empty(out)
        self.assertFalse(select([client], [], [], 0)[0])

    def test_one_deadline_even_when_bytes_keep_arriving(self):
        now = [1.0]

        class Drip(Stream):
            def recv(self, size, flags):
                result = super().recv(size, flags)
                now[0] += 0.1
                return result

        client, server = self.pair()
        slow = Drip(server)
        client.sendall(HELLO)
        out = File()
        with patch.object(transfer, "time", SimpleNamespace(monotonic=lambda: now[0])):
            self.refused(transfer.receive, slow, out, SIZE, DIGEST, timeout=1)
        self.assertTrue(0 < slow.received < len(HELLO))
        self.assertEqual(slow.sent, 0)
        self.empty(out)

    def test_preflight_shares_the_budget_with_transfer(self):
        now = [0.0]

        class SlowFirstRead(io.BytesIO):
            def read(self, n):
                if now[0] == 0:
                    now[0] += 3
                return super().read(n)

        with patch.object(transfer, "time", SimpleNamespace(monotonic=lambda: now[0])):
            client, server = self.pair()
            self.refused(transfer.send, client, SlowFirstRead(PACK), SIZE, DIGEST, timeout=2)
            self.assertFalse(select([server], [], [], 0)[0])
            now[0] = 0
            out = File()
            task = self.pool.submit(transfer.receive, server, out, SIZE, DIGEST, timeout=6)
            transfer.send(client, SlowFirstRead(PACK), SIZE, DIGEST, timeout=6)
            task.result(4)
            self.assertEqual(out.getvalue(), PACK)

    def test_stalled_or_failed_output_is_cleared(self):
        for failure in (None, 0, -1, 1 << 20, True, OSError("sensitive path")):
            class Stalled(io.BytesIO):
                def write(self, data):
                    if not self.tell():
                        return super().write(data)
                    if isinstance(failure, Exception):
                        raise failure
                    return failure

            client, server = self.pair()
            out = Stalled()
            task = self.pool.submit(transfer.receive, server, out, SIZE, DIGEST, timeout=3)
            client.sendall(HELLO)
            self.assertEqual(read_exact(client, len(READY)), READY)
            client.sendall(PACK[:4 + (128 << 10)])
            self.refused(task.result, 4)
            self.empty(out)
            self.assertFalse(select([client], [], [], 0)[0])

    def test_deadline_covers_flush_and_receipt_write_failures_roll_back(self):
        now = [0.0]

        class SlowFlush(File):
            def flush(self):
                if self.tell():
                    now[0] += 4
                super().flush()

        class CannotConfirm(Stream):
            def send(self, data, flags):
                if self.sent >= len(READY):
                    raise BrokenPipeError("sensitive address")
                return super().send(data, flags)

        for output, channel in ((SlowFlush(), Stream), (File(), CannotConfirm)):
            client, server = self.pair()
            with patch.object(transfer, "time", SimpleNamespace(monotonic=lambda: now[0])):
                task = self.pool.submit(transfer.receive, channel(server), output, SIZE, DIGEST, timeout=3)
                client.sendall(HELLO)
                self.assertEqual(read_exact(client, len(READY)), READY)
                client.sendall(PACK)
                client.shutdown(socket.SHUT_WR)
                self.refused(task.result, 4)
            self.empty(output)
            self.assertFalse(select([client], [], [], 0)[0])

    def test_sender_rechecks_after_preflight(self):
        class Changed(io.BytesIO):
            passes = 0

            def seek(self, pos):
                self.passes += 1
                if self.passes == 2:
                    super().seek(0)
                    self.write(b"nope")
                return super().seek(pos)

        client, server = self.pair()
        task = self.pool.submit(transfer.send, client, Changed(PACK), SIZE, DIGEST, timeout=3)
        self.assertEqual(read_exact(server, 88), HELLO)
        server.sendall(READY)
        self.refused(task.result, 4)
        self.assertFalse(select([server], [], [], 0)[0])


if __name__ == "__main__":
    unittest.main()
