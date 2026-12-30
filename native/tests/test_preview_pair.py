# SPDX-License-Identifier: GPL-2.0-only
"""Two synthetic compact profiles on an in-memory wire. Never opens a socket."""

import base64
from collections import Counter, deque
from contextlib import redirect_stderr, redirect_stdout
import io
from pathlib import Path
import stat
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "iroh/chat/linux"))
import preview_pair as pair  # noqa: E402


ONE, TWO = "10.77.0.1", "10.77.0.2"
MODE = "/etc/akita-compact-mode"
BOARD = "/proc/device-tree/compatible"
CMD = "/proc/cmdline"
MAC = "/sys/class/net/eth0/address"
ROUTE, FIB, V6 = "/proc/net/route", "/proc/net/fib_trie", "/proc/net/ipv6_route"
ZERO = b"0" * 32


def invite(index, *, endpoint=None, port=41234, token=7):
    raw = bytes([endpoint if endpoint is not None else index]) * 32 + bytes([10, 77, 0, index])
    raw += port.to_bytes(2, "big") + bytes([token]) * 16
    return "mm1." + base64.urlsafe_b64encode(raw).decode("ascii")


def profile(index=1):
    ip = f"10.77.0.{index}"
    return SimpleNamespace(state="ready", relay_mode=False, address=ip, addr=ip + ":41234",
                           own_id=(bytes([index]) * 32).hex(), invite=invite(index))


def files(index=1):
    return {
        MODE: b"virt\n",
        BOARD: b"linux,dummy-virt\0",
        CMD: f"console=null akita.lab=virt akita.panel=portrait akita.peer={index} net.ifnames=0\n".encode(),
        MAC: f"52:54:00:aa:77:0{index}\n".encode(),
        ROUTE: (b"Iface Destination Gateway Flags RefCnt Use Metric Mask MTU Window IRTT\n"
                b"eth0 00004D0A 00000000 0001 0 0 0 00FFFFFF 0 0 0\n"),
        FIB: (b"Main:\n    +-- 10.77.0.0/24 2 0 2\n        |-- 10.77.0.0\n           /24 link UNICAST\n"
              + f"        |-- 10.77.0.{index}\n           /32 host LOCAL\n".encode()
              + b"        |-- 10.77.0.255\n           /32 link BROADCAST\n"
                b"        |-- 127.0.0.1\n           /32 host LOCAL\n"),
        V6: (ZERO + b" 00 " + ZERO + b" 00 " + ZERO + b" ffffffff 00000001 00000000 00200200 lo\n"
             + ZERO[:-1] + b"1 80 " + ZERO + b" 00 " + ZERO + b" 00000000 00000001 00000000 80200001 lo\n"),
    }


class FakeSocket:
    def __init__(self, fixture):
        self.test = fixture
        self.queue = deque()
        self.bound = None
        self.options = {}
        self.blocking = None

    def setblocking(self, enabled):
        self.blocking = enabled

    def setsockopt(self, level, option, value):
        self.options[level, option] = value

    def bind(self, addr):
        if addr in self.test.listeners:
            raise OSError("fixture busy")
        self.test.listeners[addr] = self
        self.bound = addr

    def sendto(self, data, target):
        assert self.blocking is False
        assert self.bound[1] == target[1] == pair.PORT
        assert {self.bound[0], target[0]} == {ONE, TWO}
        assert len(data) <= pair.SIZE
        self.test.sent.append((self.bound, data))
        key = (self.bound[0], data[4:5])
        if self.test.drop[key]:
            self.test.drop[key] -= 1
        elif target in self.test.listeners:
            self.test.listeners[target].queue.append((data, self.bound))
        return len(data)

    def recvfrom(self, size):
        assert self.blocking is False and size == pair.SIZE + 1
        if not self.queue:
            raise BlockingIOError
        data, addr = self.queue.popleft()
        return data[:size], addr

    def close(self):
        if self.bound:
            del self.test.listeners[self.bound]
            self.bound = None


class PreviewPairTests(unittest.TestCase):
    def setUp(self):
        self.sent = []
        self.listeners = {}
        self.drop = Counter()
        self.nodes = files()
        self.info = SimpleNamespace(st_uid=0, st_gid=0, st_mode=stat.S_IFREG | 0o444)
        self.enterContext(patch.object(pair.os, "lstat", return_value=self.info))
        self.driver = self.enterContext(patch.object(pair.os, "readlink", return_value="../drivers/virtio_net"))
        self.interfaces = self.enterContext(patch.object(pair.os, "listdir", return_value=["lo", "eth0"]))
        self.enterContext(patch.object(pair, "_read", side_effect=lambda name, *_: self.nodes[name]))
        self.clock = self.enterContext(patch.object(pair.time, "monotonic", return_value=0))
        self.make = self.enterContext(patch.object(pair.socket, "socket", side_effect=lambda *_: FakeSocket(self)))

    def test_visibility_checks_virtual_hardware_and_exact_boot_flags_without_opening(self):
        self.assertTrue(pair.available(profile()))
        changed = ((MODE, b"akita\n"), (BOARD, b"google,zuma-akita\0google,zuma\0"),
                   (MAC, b"52:54:00:aa:77:02\n"), (CMD, b"akita.lab=virt"),
                   (CMD, files(2)[CMD]), (CMD, self.nodes[CMD] + b" akita.lab=virt"),
                   (CMD, self.nodes[CMD] + b" akita.panel=landscape"),
                   (CMD, self.nodes[CMD] + b" akita.peer=2"), (CMD, self.nodes[CMD] + b" --"))
        for key, value in changed:
            with self.subTest(key=key), patch.dict(self.nodes, {key: value}):
                self.assertFalse(pair.available(profile()))
        for field, bad in (("st_mode", stat.S_IFLNK | 0o444), ("st_mode", stat.S_IFREG | 0o644),
                           ("st_uid", 1000), ("st_gid", 1000)):
            with patch.object(self.info, field, bad):
                self.assertFalse(pair.available(profile()))
        self.driver.return_value = "../drivers/cdc_ncm"
        self.assertFalse(pair.available(profile()))
        self.make.assert_not_called()

    def test_reject_extra_interfaces_and_nonlocal_routes(self):
        for interfaces in ([], ["lo"], ["lo", "eth0", "eth1"]):
            self.interfaces.return_value = interfaces
            self.assertFalse(pair.available(profile()))
        self.interfaces.return_value = ["lo", "eth0"]
        changes = [(ROUTE, self.nodes[ROUTE].replace(b"00004D0A", b"00000000")),
                   (ROUTE, self.nodes[ROUTE].replace(b"00000000", b"02004D0A")),
                   (ROUTE, self.nodes[ROUTE] + b"eth0 00000000 02004D0A 0003 0 0 0 00000000 0 0 0\n"),
                   (FIB, files(2)[FIB]), (FIB, self.nodes[FIB] + b"|-- 10.1.1.1\n /32 host LOCAL\n"),
                   (FIB, self.nodes[FIB] + b"|-- 0.0.0.0\n /0 universe UNICAST\n"),
                   (V6, self.nodes[V6].replace(b"00200200", b"00000001")),
                   (V6, self.nodes[V6].replace(b" lo", b" eth0"))]
        for key, data in changes:
            with self.subTest(key=key), patch.dict(self.nodes, {key: data}):
                self.assertFalse(pair.available(profile()))
                with self.assertRaises(ValueError):
                    pair.Exchange(profile())
        self.make.assert_not_called()

    def test_reject_other_invites_and_states_before_opening(self):
        for field, value in [("state", "connected"), ("relay_mode", True), ("address", "127.0.0.1"),
                             ("addr", ONE + ":41235"), ("own_id", "d" * 64),
                             *(("invite", data) for data in ("mmr1.relay", "mm1." + "?" * 72,
                                  invite(1, port=0), invite(1, port=pair.PORT),
                                  invite(2, endpoint=1), invite(1) + "x"))]:
            chat = profile()
            setattr(chat, field, value)
            self.assertFalse(pair.available(chat))
            with self.assertRaises(ValueError):
                pair.Exchange(chat)
        self.make.assert_not_called()

    def test_late_second_tap_dropped_offers_and_confirmations(self):
        output = io.StringIO()
        with redirect_stdout(output), redirect_stderr(output):
            first = pair.Exchange(profile())
            self.assertEqual(first.sock.bound, (ONE, pair.PORT))
            self.assertEqual(first.sock.options[pair.socket.IPPROTO_IP, pair.socket.IP_TTL], 1)
            self.assertEqual(first.sock.options[pair.socket.SOL_SOCKET, pair.socket.SO_DONTROUTE], 1)
            self.assertEqual(self.sent, [])
            for tick in range(175):
                self.clock.return_value = tick / 10
                self.assertIsNone(first.poll())
            self.assertTrue(self.sent)
            self.assertTrue(all(len(data) == pair.HEADER for _, data in self.sent))
            self.nodes = files(2)
            second = pair.Exchange(profile(2))
            for address in ONE, TWO:
                for kind in b"I", b"A":
                    self.drop[address, kind] = 2
            results = {}
            for tick in range(175, 290):
                self.clock.return_value = tick / 10
                for index, exchange in enumerate((first, second), 1):
                    self.nodes = files(index)
                    result = exchange.poll()
                    if result is not None:
                        self.assertNotIn(index, results)
                        results[index] = result
            self.assertEqual(results, {1: invite(2), 2: invite(1)})
            self.assertEqual(self.listeners, {})
            for address in ONE, TWO:
                self.assertGreaterEqual(sum(1 for addr, data in self.sent if addr[0] == address
                                            and data[4:5] == b"A"), 5)
            first.close()
            second.close()
        self.assertEqual(output.getvalue(), "")

    def test_bad_packets_and_overflow_do_not_release_an_invite(self):
        exchange = pair.Exchange(profile())
        sock = exchange.sock
        peer = (TWO, pair.PORT)
        remote = b"Q" * 12
        hello = pair.MAGIC + b"H" + remote + exchange.nonce
        old = pair.MAGIC + b"A" + remote + b"X" * 12 + invite(2).encode()
        sock.queue.extend([(hello, (ONE, pair.PORT)), (hello, (TWO, 99)), (old, peer)])
        sock.queue.extend((b"X" * 900, peer) for _ in range(20))
        exchange.poll()
        self.assertEqual(len(sock.queue), 15)
        for tick in (1, 2, 3):
            self.clock.return_value = tick
            exchange.poll()
        self.assertTrue(all(len(data) == pair.HEADER for _, data in self.sent))
        # A peer may answer the challenge but supply a stale, foreign or malformed ticket.
        sock.queue.append((hello, peer))
        for offer in (invite(1), invite(2, endpoint=1), invite(2, port=0), invite(2) + "x", "mmr1.relay"):
            sock.queue.append((pair.MAGIC + b"A" + remote + exchange.nonce + offer.encode(), peer))
        self.assertIsNone(exchange.poll())
        self.assertIsNone(exchange.received)
        exchange.close()
        self.assertFalse(self.listeners)
        self.assertIsNone(exchange.poll())

    def test_expiry_bind_failure_and_cancellation_release_socket(self):
        first = pair.Exchange(profile())
        with self.assertRaises(OSError):
            pair.Exchange(profile())
        self.assertEqual(len(self.listeners), 1)
        self.clock.return_value = 30
        with self.assertRaises(TimeoutError):
            first.poll()
        self.assertEqual(self.sent, [])
        self.assertIsNone(first.invite)
        for field, value in (("state", "dialing"), ("invite", invite(1, token=33))):
            chat = profile()
            exchange = pair.Exchange(chat)
            setattr(chat, field, value)
            with self.assertRaises(ValueError):
                exchange.poll()
            self.assertFalse(self.listeners)
        active = pair.Exchange(profile())
        self.interfaces.return_value = ["lo", "eth0", "wlan0"]
        with self.assertRaises(ValueError):
            active.poll()
        self.assertFalse(self.listeners)
        self.assertFalse(self.sent)


if __name__ == "__main__":
    unittest.main()
