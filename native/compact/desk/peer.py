# SPDX-License-Identifier: GPL-2.0-only
"""One in-process peer for the private QEMU preview.

The VM end is an unnamed AF_UNIX datagram pair. No TAP, raw socket,
host adapter, routing or Internet. This peer stands in for the second
virtual phone. Only one pinned chat port can reach a loopback client.
"""
import base64
from contextlib import contextmanager
import select
import socket
import struct
import threading

from apps import host_chat, invite_guest


LOOP = "127.0.0.1"
PHONE = bytes((10, 77, 0, 1))
MAC = bytes((10, 77, 0, 2))
PHONE_NIC = bytes.fromhex("525400aa7701")
MAC_NIC = bytes.fromhex("525400aa7702")
IP = b"\x08\x00"
ARP = b"\x08\x06"
V4 = b"\x00\x01\x08\x00\x06\x04"
BROADCAST = b"\xff" * 6
MAX_DATA = 1472


def ticket(raw):
    if not isinstance(raw, bytes) or len(raw) != 76:
        raise ValueError
    value = raw.decode("ascii")
    identity, address = invite_guest.endpoint(value, 1)
    port = int(address.split(":")[1])
    # The virtual Linux helper requests an ephemeral port from the kernel.
    if not 32768 <= port <= 60999 or identity == "0" * 64 or not any(base64.urlsafe_b64decode(raw[4:])[38:]):
        raise ValueError
    return value, port


def _sum(data):
    if len(data) % 2:
        data += b"\0"
    total = sum(struct.unpack(f"!{len(data) // 2}H", data))
    while total > 0xffff:
        total = (total & 0xffff) + (total >> 16)
    return (~total & 0xffff).to_bytes(2, "big")


def _to_phone(data, public, guest):
    # One UDP datagram on the virtual wire. Drop larger probes rather
    # than implementing IP fragmentation in the test peer.
    if not 1 <= len(data) <= MAX_DATA:
        return None
    length = 8 + len(data)
    udp = struct.pack("!HHH", public, guest, length)
    check = _sum(MAC + PHONE + b"\0\x11" + udp[4:] + udp + b"\0\0" + data)
    header = struct.pack("!BBHHHBB", 0x45, 0, length + 20, 0, 0x4000, 64, 17)
    digest = _sum(header + b"\0\0" + MAC + PHONE)
    return (PHONE_NIC + MAC_NIC + IP + header + digest + MAC + PHONE + udp
            + (check if check != b"\0\0" else b"\xff\xff") + data)


def _from_phone(frame, public, guest):
    """Return (virtual neighbor response, local data) or drop the frame."""
    if frame[6:12] != PHONE_NIC or frame[:6] not in (MAC_NIC, BROADCAST):
        return None, None
    if frame[12:14] == ARP and 42 <= len(frame) <= 60:
        if (frame[14:32] == V4 + b"\0\1" + PHONE_NIC + PHONE and frame[38:42] == MAC
                and frame[32:38] in (bytes(6), MAC_NIC)):
            return PHONE_NIC + MAC_NIC + ARP + V4 + b"\0\2" + MAC_NIC + MAC + PHONE_NIC + PHONE, None
        return None, None
    if (frame[:6] != MAC_NIC or frame[12:14] != IP or not 43 <= len(frame) <= 1514
            or frame[14] != 0x45 or frame[20:22] not in (b"\0\0", b"\x40\0")
            or not frame[22] or frame[23] != 17 or frame[26:34] != PHONE + MAC
            or _sum(frame[14:34]) != b"\0\0"):
        return None, None
    src, dest, size = struct.unpack("!HHH", frame[34:40])
    if (src != guest or dest != public or not 8 < size <= MAX_DATA + 8
            or len(frame) not in (34 + size, max(34 + size, 60))
            or int.from_bytes(frame[16:18], "big") != 20 + size):
        return None, None
    segment = frame[34:34 + size]
    if (segment[6:8] != b"\0\0" and
            _sum(PHONE + MAC + b"\0\x11" + segment[4:6] + segment) != b"\0\0"):
        return None, None
    return None, segment[8:]


class Peer:
    """Drain the isolated hub during upload. Expose a port only with a valid invite."""

    def __init__(self, wire):
        if wire.family != socket.AF_UNIX or wire.type != socket.SOCK_DGRAM:
            raise ValueError
        self.wire = wire
        self.wire.setblocking(False)
        self.stop = threading.Event()
        self.done = threading.Event()
        self.forward = None

    def share(self, raw):
        invite, guest = ticket(raw)
        if self.done.is_set() or self.stop.is_set() or self.forward is not None:
            raise RuntimeError
        udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            udp.bind((LOOP, 0))
            udp.setblocking(False)
            public = udp.getsockname()[1]
            local = host_chat._local_invite(invite, public)
            self.forward = udp, public, guest
            return local
        except BaseException:
            udp.close()
            raise

    def pump(self):
        client = None
        try:
            while not self.stop.is_set():
                active = self.forward
                sockets = [self.wire] if active is None else [self.wire, active[0]]
                ready, _, _ = select.select(sockets, [], [], .08)
                try:
                    if self.wire in ready:
                        frame = self.wire.recv(2048)
                        if not frame:
                            return
                        if active and client:
                            udp, public, guest = active
                            answer, body = _from_phone(frame, public, guest)
                            if answer:
                                self.wire.send(answer)
                            elif body:
                                udp.send(body)
                    if active and active[0] in ready:
                        udp, public, guest = active
                        data, source = udp.recvfrom(MAX_DATA + 1)
                        if (source[0] != LOOP or source[1] < 1024 or source[1] == public
                                or client not in (None, source)):
                            continue
                        packet = _to_phone(data, public, guest)
                        if packet:
                            if client is None:
                                udp.connect(source)
                                client = source
                            self.wire.send(packet)
                except BlockingIOError:
                    # QUIC tolerates packet loss. Never block the desktop on
                    # a full queue or accumulate a second unbounded queue.
                    continue
        except (OSError, ValueError):
            pass
        finally:
            self.done.set()


@contextmanager
def private_pair():
    """Pass only the second descriptor to the child QEMU process."""
    a, b = socket.socketpair(socket.AF_UNIX, socket.SOCK_DGRAM)
    with a, b:
        session = Peer(a)
        worker = threading.Thread(target=session.pump, daemon=True)
        worker.start()
        try:
            yield session, b
        finally:
            session.stop.set()
            worker.join(timeout=2)
            if session.forward:
                session.forward[0].close()
