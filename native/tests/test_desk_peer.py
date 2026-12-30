# SPDX-License-Identifier: GPL-2.0-only
"""In-memory Ethernet fixtures and scripted readiness. No sockets or VM."""

import base64
from pathlib import Path
import socket
import struct
import sys
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, Mock, call, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from compact.desk import peer  # noqa: E402


PHONE = bytes((10, 77, 0, 1))
DESK = bytes((10, 77, 0, 2))
PHONE_NIC = bytes.fromhex("525400aa7701")
DESK_NIC = bytes.fromhex("525400aa7702")
BROADCAST = b"\xff" * 6
GUEST, PUBLIC = 43721, 51722
CLIENT = ("127.0.0.1", 54723)
OTHER = ("127.0.0.1", 54724)
IDENTITY = bytes(range(32))
TOKEN = bytes(range(240, 256))
ARP = bytes.fromhex("0806000108000604")


def invite(port=GUEST, address=PHONE, identity=IDENTITY, token=TOKEN):
    payload = identity + address + port.to_bytes(2, "big") + token
    return b"mm1." + base64.urlsafe_b64encode(payload)


def checksum(data):
    """Independent one's-complement sum, including an odd final high byte."""
    total = 256 * sum(data[::2]) + sum(data[1::2])
    value = (-total) % 65535 if total else 65535
    return value.to_bytes(2, "big")


def arp(mac=bytes(6), dest=BROADCAST):
    return dest + PHONE_NIC + ARP + b"\0\1" + PHONE_NIC + PHONE + mac + DESK


REPLY = PHONE_NIC + DESK_NIC + ARP + b"\0\2" + DESK_NIC + DESK + PHONE_NIC + PHONE


def datagram(data, *, source=PHONE, destination=DESK, src_port=GUEST, dst_port=PUBLIC,
             first=0x45, fragment=0x4000, ttl=64, protocol=17, ip_size=None, udp_size=None, check=True):
    """Make a guest packet, recomputing checksums even for invalid fields."""
    if udp_size is None:
        udp_size = len(data) + 8
    if ip_size is None:
        ip_size = len(data) + 28
    addresses = source + destination
    head = struct.pack("!BBHHHBB", first, 0, ip_size, 5, fragment, ttl, protocol)
    ip = head + checksum(head + bytes(2) + addresses) + addresses
    ports = struct.pack("!HHH", src_port, dst_port, udp_size)
    pseudo = addresses + struct.pack("!BBH", 0, protocol, udp_size)
    digest = checksum(pseudo + ports + bytes(2) + data)
    if digest == bytes(2):
        digest = b"\xff\xff"
    return DESK_NIC + PHONE_NIC + b"\x08\x00" + ip + ports + (digest if check else bytes(2)) + data


def flip(frame, at):
    return frame[:at] + bytes([frame[at] ^ 1]) + frame[at+1:]


class Tickets(unittest.TestCase):
    def test_exact_virtual_phone_and_ephemeral_port_range(self):
        for port in (32768, GUEST, 60999):
            data = invite(port)
            self.assertEqual(len(data), 76)
            self.assertEqual(peer.ticket(data), (data.decode("ascii"), port))
        one_bit = invite(identity=bytes(31) + b"\1", token=bytes(15) + b"\1")
        self.assertEqual(peer.ticket(one_bit), (one_bit.decode("ascii"), GUEST))

    def test_reject_bad_encoding_scope_reserved_ports_and_empty_credentials(self):
        data = invite()
        invalid = [
            None, data.decode("ascii"), bytearray(data), data[:-1], data + b"\n",
            b"mm2." + data[4:], b"mm1:" + data[4:], invite(address=DESK),
            invite(address=b"\x7f\0\0\1"), invite(identity=bytes(32)), invite(token=bytes(16)),
            *(invite(port) for port in (0, 1, 1023, 32767, 61000, 65535)),
            *(data[:-1] + trailer for trailer in (b"=", b"/", b"+", b" ", b"\xff")),
        ]
        for index, value in enumerate(invalid):
            with self.subTest(case=index), self.assertRaises(ValueError):
                peer.ticket(value)


class Frames(unittest.TestCase):
    def drop(self, frame):
        self.assertEqual(peer._from_phone(frame, PUBLIC, GUEST), (None, None))

    def test_outgoing_udp_addresses_lengths_checksums_and_limits(self):
        for length in (1, 2, 17, 18, 19, 1471, 1472):
            data = bytes(i % 251 for i in range(length))
            frame = peer._to_phone(data, PUBLIC, GUEST)
            self.assertEqual(len(frame), length + 42)
            self.assertEqual(frame[:14], PHONE_NIC + DESK_NIC + b"\x08\x00")
            self.assertEqual(struct.unpack("!BBHHHBB", frame[14:24]),
                             (0x45, 0, 28 + length, 0, 0x4000, 64, 17))
            self.assertEqual(frame[26:34], DESK + PHONE)
            self.assertEqual(checksum(frame[14:34]), bytes(2))
            self.assertEqual(struct.unpack("!HHH", frame[34:40]), (PUBLIC, GUEST, 8 + length))
            pseudo = DESK + PHONE + b"\0\x11" + (length + 8).to_bytes(2, "big")
            self.assertNotEqual(frame[40:42], bytes(2))
            self.assertEqual(checksum(pseudo + frame[34:]), bytes(2))
            self.assertEqual(frame[42:], data)
            self.drop(frame)  # A reflected outgoing packet is not a phone response.
        for data in (b"", bytes(1473), bytes(65536)):
            self.assertIsNone(peer._to_phone(data, PUBLIC, GUEST))

    def test_computed_zero_is_encoded_as_all_ones(self):
        prefix = DESK + PHONE + struct.pack("!HHHHHH", 17, 10, PUBLIC, GUEST, 10, 0)
        data = checksum(prefix)
        self.assertEqual(checksum(prefix + data), bytes(2))
        self.assertEqual(peer._to_phone(data, PUBLIC, GUEST)[40:42], b"\xff\xff")

    def test_only_arp_requests_from_phone_for_this_neighbor(self):
        for dest in (BROADCAST, DESK_NIC):
            for target in (bytes(6), DESK_NIC):
                request = arp(target, dest)
                for length in (42, 60):
                    frame = request.ljust(length, b"\0")
                    self.assertEqual(peer._from_phone(frame, PUBLIC, GUEST), (REPLY, None))
        request = arp()
        for at in (0, 6, 12, 14, 16, 18, 19, 21, 22, 28, 32, 38, 41):
            with self.subTest(byte=at):
                self.drop(flip(request, at))
        for frame in (request[:-1], request.ljust(61, b"\0"), REPLY, arp(PHONE_NIC)):
            self.drop(frame)

    def test_guest_udp_df_optional_checksum_and_ethernet_padding(self):
        for body in (b"a", b"ab", bytes(17), bytes(18), bytes(19), bytes(1472)):
            for fragment in (0, 0x4000):
                for check in (True, False):
                    frame = datagram(body, fragment=fragment, check=check)
                    for packet in (frame, frame.ljust(60, b"\xaa")):
                        self.assertEqual(peer._from_phone(packet, PUBLIC, GUEST), (None, body))

    def test_ip_scope_ports_fragments_ttl_and_options(self):
        for change in (
            dict(source=DESK), dict(destination=PHONE), dict(source=bytes(4)),
            dict(destination=b"\xff"*4), dict(src_port=GUEST+1), dict(dst_port=PUBLIC-1),
            dict(first=0x46), dict(first=0x65), dict(first=0x44), dict(ttl=0),
            dict(protocol=6), dict(protocol=1), dict(fragment=1), dict(fragment=0x2000),
            dict(fragment=0x8000), dict(fragment=0x4001),
        ):
            with self.subTest(change=change):
                self.drop(datagram(b"synthetic", **change))
        packet = datagram(b"fixture")
        self.drop(BROADCAST + packet[6:])
        self.drop(packet[:12] + b"\x86\xdd" + packet[14:])
        self.drop(packet[:12] + b"\x81\x00\0\1" + packet[12:])
        for at in (0, 6, 12, 15, 24, 25, 40, 41, 42, len(packet)-1):
            self.drop(flip(packet, at))

    def test_inconsistent_lengths_truncation_and_unexpected_suffixes(self):
        packet = datagram(b"ab")
        for n in range(len(packet)):
            self.drop(packet[:n])
        for size in (0, 7, 8, 9, 11, 1481, 65535):
            self.drop(datagram(b"ab", udp_size=size, check=False))
        for size in (0, 20, 29, 31, 65535):
            self.drop(datagram(b"ab", ip_size=size))
        for packet in (datagram(b"").ljust(60, b"\0"), datagram(bytes(1473)), packet + b"x",
                       packet.ljust(59, b"\0"), packet.ljust(61, b"\0"), datagram(bytes(19)) + b"x"):
            self.drop(packet)


def fake_socket(name, family=socket.AF_UNIX, kind=socket.SOCK_DGRAM):
    channel = MagicMock(name=name, family=family, type=kind)
    channel.close.return_value = None
    channel.__enter__.return_value = channel
    channel.__exit__.side_effect = lambda *_: channel.close()
    return channel


class SessionTests(unittest.TestCase):
    def setUp(self):
        self.wire = fake_socket("wire")
        self.child = fake_socket("child")
        self.udp = fake_socket("loopback", socket.AF_INET)
        self.udp.getsockname.return_value = ("127.0.0.1", PUBLIC)
        self.make = Mock(return_value=self.udp)
        self.pair = Mock(return_value=(self.wire, self.child))
        self.wait = Mock()
        self.worker = Mock()
        self.thread = Mock(return_value=self.worker)
        self.inet_aton = Mock(return_value=bytes((127, 0, 0, 1)))
        self.enterContext(patch.object(peer, "socket", SimpleNamespace(
            socket=self.make, socketpair=self.pair, AF_UNIX=socket.AF_UNIX,
            AF_INET=socket.AF_INET, SOCK_DGRAM=socket.SOCK_DGRAM)))
        self.enterContext(patch.object(peer.host_chat, "socket", SimpleNamespace(inet_aton=self.inet_aton)))
        self.enterContext(patch.object(peer, "select", SimpleNamespace(select=self.wait)))
        self.enterContext(patch.object(peer, "threading", SimpleNamespace(Thread=self.thread, Event=threading.Event)))

    def pump(self, session, events):
        """Run synchronously. A readiness event can expose wire, UDP, both or neither."""
        schedule = iter(events)

        def ready(readers, writers, errors, timeout):
            expected = [self.wire] if session.forward is None else [self.wire, self.udp]
            self.assertEqual((readers, writers, errors), (expected, [], []))
            self.assertTrue(0 < timeout <= .1)
            event = next(schedule, None)
            if event is None:
                session.stop.set()
                return [], [], []
            if isinstance(event, Exception):
                raise event
            if callable(event):
                event = event()
            return [{"W": self.wire, "U": self.udp}[kind] for kind in event], [], []

        self.wait.side_effect = ready
        session.pump()
        self.assertTrue(session.done.is_set())
        self.assertIsNone(next(schedule, None))

    def test_only_unix_datagram_wires_allowed(self):
        for family, kind in ((socket.AF_INET, socket.SOCK_DGRAM), (socket.AF_UNIX, socket.SOCK_STREAM)):
            channel = fake_socket("wrong", family, kind)
            with self.assertRaises(ValueError):
                peer.Peer(channel)
            channel.setblocking.assert_not_called()
        self.make.assert_not_called()

    def test_share_once_on_loopback_replacing_only_address_and_port(self):
        session = peer.Peer(self.wire)
        self.wire.setblocking.assert_called_once_with(False)
        with self.assertRaises(ValueError):
            session.share(invite(token=bytes(16)))
        self.make.assert_not_called()
        self.assertIsNone(session.forward)
        local = session.share(invite())
        self.assertEqual(local, invite(PUBLIC, bytes((127, 0, 0, 1))).decode("ascii"))
        self.assertEqual(session.forward, (self.udp, PUBLIC, GUEST))
        self.inet_aton.assert_called_once_with("127.0.0.1")
        self.udp.bind.assert_called_once_with(("127.0.0.1", 0))
        self.udp.setblocking.assert_called_once_with(False)
        self.udp.connect.assert_not_called()
        with self.assertRaises(RuntimeError):
            session.share(invite(port=GUEST+1))
        self.make.assert_called_once_with(socket.AF_INET, socket.SOCK_DGRAM)

    def test_failed_setup_closes_udp_without_publishing(self):
        session = peer.Peer(self.wire)
        self.udp.bind.side_effect = OSError
        with self.assertRaises(OSError):
            session.share(invite())
        self.udp.close.assert_called_once_with()
        self.assertIsNone(session.forward)
        self.udp.bind.side_effect = None
        self.udp.getsockname.return_value = ("127.0.0.1", 1023)
        with self.assertRaises(ValueError):
            session.share(invite())
        self.assertIsNone(session.forward)
        self.assertEqual(self.udp.close.call_count, 2)
        self.wire.close.assert_not_called()

    def test_upload_and_unclaimed_peer_never_answer_unsolicited_packets(self):
        session = peer.Peer(self.wire)

        def share():
            self.make.assert_not_called()
            session.share(invite())
            return "W"

        self.wire.recv.side_effect = [arp(), datagram(b"old"), arp(), datagram(b"unclaimed")]
        self.pump(session, ["W", share, "W", "W"])
        self.assertEqual(self.wire.recv.call_args_list, [call(2048)]*4)
        self.wire.send.assert_not_called()
        self.udp.send.assert_not_called()
        self.udp.connect.assert_not_called()

    def test_first_eligible_local_source_wins_and_reverse_is_pinned(self):
        session = peer.Peer(self.wire)
        session.share(invite())
        rejected = [
            (b"wrong", ("192.0.2.1", 44001)), (b"alias", ("127.0.0.2", 44002)),
            (b"reserved", ("127.0.0.1", 1023)), (b"self", ("127.0.0.1", PUBLIC)),
            (b"", OTHER), (bytes(1473), OTHER),
        ]
        self.udp.recvfrom.side_effect = rejected + [
            (b"first", CLIENT), (b"ignored", OTHER), (b"second", CLIENT)]
        self.wire.recv.side_effect = [arp(), datagram(b"wrong", src_port=GUEST+1), datagram(b"reply")]
        self.pump(session, ["U"] * len(rejected) + ["U", "W", "WU", "WU"])
        self.udp.connect.assert_called_once_with(CLIENT)
        self.assertEqual(self.udp.recvfrom.call_args_list, [call(1473)]*(len(rejected)+3))
        self.assertEqual(self.wire.send.call_args_list, [
            call(peer._to_phone(b"first", PUBLIC, GUEST)), call(REPLY),
            call(peer._to_phone(b"second", PUBLIC, GUEST)),
        ])
        self.udp.send.assert_called_once_with(b"reply")
        self.udp.sendto.assert_not_called()

    def test_backpressure_discards_packets_without_retry_or_switching_client(self):
        session = peer.Peer(self.wire)
        session.share(invite())
        self.udp.recvfrom.side_effect = [BlockingIOError, (b"first", CLIENT), (b"next", CLIENT)]
        self.wire.recv.side_effect = [BlockingIOError, datagram(b"lost"), datagram(b"kept")]
        self.wire.send.side_effect = [BlockingIOError, 42]
        self.udp.send.side_effect = [BlockingIOError, 4]
        self.pump(session, ["U", "U", "W", "W", "W", "U"])
        self.udp.connect.assert_called_once_with(CLIENT)
        self.assertEqual(self.wire.send.call_args_list, [
            call(peer._to_phone(b"first", PUBLIC, GUEST)), call(peer._to_phone(b"next", PUBLIC, GUEST))])
        self.assertEqual(self.udp.send.call_args_list, [call(b"lost"), call(b"kept")])

    def test_closed_wire_select_failures_and_stop_forbid_later_sharing(self):
        for event in ("W", ValueError(), OSError()):
            session = peer.Peer(self.wire)
            self.wire.recv.return_value = b""
            self.pump(session, [event])
            self.assertFalse(session.stop.is_set())
            with self.assertRaises(RuntimeError):
                session.share(invite())
        session = peer.Peer(self.wire)
        session.stop.set()
        with self.assertRaises(RuntimeError):
            session.share(invite())
        self.wait.reset_mock()
        self.pump(session, [])
        self.wait.assert_not_called()
        self.make.assert_not_called()

    def test_pair_owns_both_descriptors_and_joins_even_without_a_ticket(self):
        with peer.private_pair() as (session, child):
            self.assertIs(child, self.child)
            self.assertIs(session.wire, self.wire)
            self.pair.assert_called_once_with(socket.AF_UNIX, socket.SOCK_DGRAM)
            self.thread.assert_called_once_with(target=session.pump, daemon=True)
            self.worker.start.assert_called_once_with()
            self.assertFalse(session.stop.is_set())
        self.assertTrue(session.stop.is_set())
        self.worker.join.assert_called_once_with(timeout=2)
        self.wire.close.assert_called_once_with()
        self.child.close.assert_called_once_with()
        self.make.assert_not_called()

    def test_pair_closes_everything_on_caller_error(self):
        with self.assertRaisesRegex(RuntimeError, "fixture"):
            with peer.private_pair() as (session, _):
                session.share(invite())
                self.udp.close.assert_not_called()
                self.worker.join.side_effect = lambda **_: self.assertTrue(session.stop.is_set())
                raise RuntimeError("fixture")
        self.worker.join.assert_called_once_with(timeout=2)
        for channel in (self.udp, self.wire, self.child):
            channel.close.assert_called_once_with()

    def test_worker_start_failure_does_not_leak_descriptors(self):
        self.worker.start.side_effect = RuntimeError("fixture")
        with self.assertRaises(RuntimeError), peer.private_pair():
            self.fail("worker was not started")
        self.worker.join.assert_not_called()
        self.wire.close.assert_called_once_with()
        self.child.close.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
