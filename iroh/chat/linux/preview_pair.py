# SPDX-License-Identifier: GPL-2.0-only
"""Manual invite exchange for two isolated QEMU phones.

On the sharing page show a button only if available(chat). Construct
Exchange(chat) on a tap and call poll() from the existing GTK timer. None
means pending. Put a returned string in the entry for the user to review.
Never activate Connect. Close on cancellation, page exit or shutdown. Handle
ValueError and OSError (including TimeoutError) with a fixed UI notice.

This is a convenience for a trusted virtual wire. The exchange does not
authenticate a person. Compare the full IDs before accepting a chat.
"""

import base64
import os
from pathlib import Path
import re
import socket
import stat
import time


FULL_DESKTOP = Path(__file__).resolve().parent == Path("/usr/local/lib/akita/call-preview")
PORT = 24771
MAGIC = b"MMP1"
EMPTY = bytes(12)
HEADER = len(MAGIC) + 1 + 2 * len(EMPTY)
SIZE = HEADER + 76


def _require(condition):
    if not condition:
        raise ValueError("Private preview unavailable")


def _read(path, limit=4096):
    with open(path, "rb") as src:
        data = src.read(limit + 1)
    _require(len(data) <= limit)
    return data


def _routes(local):
    # The only main IPv4 route is the directly connected 10.77.0.0/24.
    rows = _read("/proc/net/route").splitlines()
    _require(len(rows) == 2 and rows[0].split()[:2] == [b"Iface", b"Destination"])
    route = rows[1].split()
    _require(len(route) == 11 and route[:4] == [b"eth0", b"00004D0A", b"00000000", b"0001"]
             and route[7] == b"00FFFFFF")
    # Check local addresses and any additional routing tables too.
    allowed = {
        (b"127.0.0.0", b"/8 host LOCAL"), (b"127.0.0.1", b"/32 host LOCAL"),
        (b"127.255.255.255", b"/32 link BROADCAST"),
        (b"10.77.0.0", b"/24 link UNICAST"), (b"10.77.0.0", b"/32 link BROADCAST"),
        (b"10.77.0.255", b"/32 link BROADCAST"), (local, b"/32 host LOCAL"),
    }
    found = set()
    leaf = None
    for row in _read("/proc/net/fib_trie", 16384).splitlines():
        row = row.strip()
        if row.startswith(b"|-- "):
            leaf = row[4:]
        elif row.startswith(b"/"):
            _require((leaf, row) in allowed)
            found.add((leaf, row))
    _require((local, b"/32 host LOCAL") in found and (b"10.77.0.0", b"/24 link UNICAST") in found)
    # Allow only ::1 and the kernel's unreachable null route on lo.
    zero = b"0" * 32
    for row in _read("/proc/net/ipv6_route").splitlines():
        fields = row.split()
        _require(len(fields) == 10 and fields[-1] == b"lo" and fields[2:5] == [zero, b"00", zero])
        _require(fields[:2] == [zero[:-1] + b"1", b"80"] or
                 (fields[:2] == [zero, b"00"] and int(fields[8], 16) & 0x200))


def _invite(value, address):
    _require(isinstance(value, bytes) and re.fullmatch(rb"mm1\.[A-Za-z0-9_-]{72}", value))
    raw = base64.urlsafe_b64decode(value[4:])
    port = int.from_bytes(raw[36:38], "big")
    _require(raw[32:36] == socket.inet_aton(address) and port not in (0, PORT) and raw[:32] != bytes(32))
    return raw[:32].hex(), port


def check_link(address):
    """Require one end of the isolated two-machine QEMU link."""
    if FULL_DESKTOP:
        # Only the ephemeral full desktop includes the second network adapter.
        # Never fall back to a different profile if its validation fails.
        from full_pair import check_link as check_full_link
        return check_full_link(address)
    _require(address in ("10.77.0.1", "10.77.0.2"))
    marker = "/etc/akita-compact-mode"
    info = os.lstat(marker)
    _require(stat.S_ISREG(info.st_mode) and info.st_uid == info.st_gid == 0
             and stat.S_IMODE(info.st_mode) == 0o444 and _read(marker) == b"virt\n")
    _require(_read("/proc/device-tree/compatible") == b"linux,dummy-virt\0")
    peer = int(address[-1])
    args = _read("/proc/cmdline").split()
    expected = [b"akita.lab=virt", b"akita.panel=portrait", f"akita.peer={peer}".encode()]
    _require(b"--" not in args and sorted(arg for arg in args if arg.startswith(b"akita.")) == expected)
    _require(set(os.listdir("/sys/class/net")) == {"lo", "eth0"})
    _require(Path(os.readlink("/sys/class/net/eth0/device/driver")).name == "virtio_net")
    _require(_read("/sys/class/net/eth0/address").strip() == f"52:54:00:aa:77:0{peer}".encode())
    _routes(address.encode())
    return peer


def _profile(chat):
    _require(chat.state == "ready" and not chat.relay_mode)
    peer = check_link(chat.address)
    _require(isinstance(chat.invite, str) and len(chat.invite) == 76)
    invite = chat.invite.encode("ascii")
    own, port = _invite(invite, chat.address)
    _require(own == chat.own_id and chat.addr == f"{chat.address}:{port}")
    return invite, (f"10.77.0.{3 - peer}", PORT)


def available(chat):
    """Read local profile data only. This never opens a socket."""
    try:
        _profile(chat)
    except (AttributeError, OSError, ValueError):
        return False
    return True


class Exchange:
    """A single opt-in exchange. Poll every 50–150 ms until done or cancelled."""

    def __init__(self, chat):
        self.invite, self.remote = _profile(chat)
        self.chat = chat
        self.nonce = os.urandom(len(EMPTY))
        self.other = EMPTY
        self.proven = self.acked = False
        self.received = None
        self.repeats = 0
        self.deadline = time.monotonic() + 30
        self.next_send = 0
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            self.sock.setblocking(False)
            self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_DONTROUTE, 1)
            self.sock.setsockopt(socket.IPPROTO_IP, socket.IP_TTL, 1)
            self.sock.bind((chat.address, PORT))
        except OSError:
            self.close()
            raise

    def _receive(self, data):
        # H = hello, I = invite, A = invite plus acknowledgement. Echo a
        # fresh challenge before sending any invite. Never trust an old offer.
        if len(data) not in (HEADER, SIZE) or not data.startswith(MAGIC):
            return
        kind, sender, echo = data[4:5], data[5:17], data[17:HEADER]
        if sender in (self.nonce, EMPTY):
            return
        if kind == b"H" and len(data) == HEADER:
            if self.received is None and echo in (self.nonce, EMPTY):
                self.other = sender
                self.proven = echo == self.nonce
            return
        if kind not in (b"I", b"A") or sender != self.other or echo != self.nonce:
            return
        offer = data[HEADER:]
        try:
            remote_id, _ = _invite(offer, self.remote[0])
        except ValueError:
            return
        if remote_id == self.chat.own_id or self.received not in (None, offer):
            return
        self.received = offer
        self.acked |= kind == b"A"

    def poll(self):
        """Return None while waiting, or the other phone's invite exactly once."""
        if self.sock is None:
            return None
        try:
            now = time.monotonic()
            if now >= self.deadline:
                raise TimeoutError("Preview exchange expired")
            _require(_profile(self.chat) == (self.invite, self.remote))
            for _ in range(8):
                try:
                    packet, source = self.sock.recvfrom(SIZE + 1)
                except (BlockingIOError, ConnectionRefusedError):
                    break
                if source == self.remote:
                    self._receive(packet)
            if now < self.next_send:
                return None
            self.next_send = now + 0.25
            kind = b"A" if self.received else b"I" if self.proven else b"H"
            data = MAGIC + kind + self.nonce + self.other
            if kind != b"H":
                data += self.invite
            try:
                self.sock.sendto(data, self.remote)
            except (BlockingIOError, ConnectionRefusedError):
                return None
            if self.acked:
                self.repeats += 1
                if self.repeats >= 5:
                    value = self.received.decode("ascii")
                    self.close()
                    return value
            return None
        except (OSError, ValueError):
            self.close()
            raise

    def close(self):
        if self.sock is not None:
            self.sock.close()
            self.sock = None
        self.chat = self.invite = self.received = None
