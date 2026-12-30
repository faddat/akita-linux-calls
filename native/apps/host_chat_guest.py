# SPDX-License-Identifier: GPL-2.0-only
"""Private datagram framing and the handset side of the single-phone chat preview."""
import os
from pathlib import Path
import select
import socket
import sys


PHONE = "10.77.0.1"
LOCAL = "127.0.0.1"
MAX_PACKET = 65507  # IPv4 UDP payload limit


def _checked_socket(app_pid, port):
    """Match the specific UDP socket to the GTK application's running handset child."""
    proc = Path("/proc")
    low, high = map(int, (proc / "sys/net/ipv4/ip_local_port_range").read_text().split())
    if os.geteuid() != 1000 or not max(low, 1024) <= port <= high:
        raise ValueError
    # /proc/net/udp represents the IPv4 address in native byte order.
    address = int.from_bytes(socket.inet_aton(PHONE), sys.byteorder)
    target = f"{address:08X}:{port:04X}"
    rows = (line.split() for line in (proc / "net/udp").read_text().splitlines()[1:])
    row, = [fields for fields in rows if fields[1] == target]
    if row[2:4] != ["00000000:0000", "07"] or row[7] != "1000" or int(row[9]) <= 0:
        raise ValueError
    inode = f"socket:[{row[9]}]"
    for child in proc.glob("[0-9]*"):
        try:
            if child.stat().st_uid != 1000 or not (child / "exe").samefile("/usr/local/bin/mm-chat"):
                continue
            if (child / "cmdline").read_bytes() != b"/usr/local/bin/mm-chat\0--stdio\0":
                continue
            if ["PPid:", str(app_pid)] not in [s.split() for s in (child / "status").read_text().splitlines()]:
                continue
            for fd in (child / "fd").iterdir():
                if os.readlink(fd) == inode:
                    return fd, inode
        except (FileNotFoundError, PermissionError, ProcessLookupError):
            continue
    raise ValueError


def _pump(udp, reader, writer, active, *, handset):
    """Only transport lengths and datagrams. No address or control fields on the stream."""
    own = udp.getsockname()
    if own[0] != (PHONE if handset else LOCAL):
        raise ValueError
    peer = udp.getpeername() if handset else None
    if handset and peer[0] != PHONE:
        raise ValueError
    os.set_blocking(reader, False)
    os.set_blocking(writer, False)
    udp.setblocking(False)
    incoming, outgoing = bytearray(), bytearray()
    while active():
        reads = [reader, udp] if len(outgoing) < MAX_PACKET else [reader]
        ready, writable, _ = select.select(reads, [writer] if outgoing else [], [], 0.25)
        if reader in ready:
            chunk = os.read(reader, 65536)
            if not chunk:
                return
            incoming.extend(chunk)
            offset = 0
            while len(incoming) >= offset + 2:
                size = int.from_bytes(incoming[offset:offset+2], "big")
                if not 1 <= size <= MAX_PACKET:
                    raise ValueError
                end = offset + 2 + size
                if end > len(incoming):
                    break
                if peer is not None and active():
                    udp.send(incoming[offset+2:end])
                offset = end
            del incoming[:offset]
        if udp in ready:
            packet, source = udp.recvfrom(65536)
            if packet and source != own and source[0] == own[0] and source[1] >= 1024:
                if peer is None:
                    # Lock the Mac endpoint to the first local sender for this entire session.
                    udp.connect(source)
                    peer = source
                if source == peer:
                    outgoing.extend(len(packet).to_bytes(2, "big"))
                    outgoing.extend(packet)
        if writable:
            try:
                sent = os.write(writer, outgoing)
            except BlockingIOError:
                continue
            if not sent:
                return
            del outgoing[:sent]


def serve(view):
    """Read the live GTK invite locally. Nothing on stdin can specify a destination."""
    import gi
    gi.require_version("Atspi", "2.0")
    from gi.repository import Atspi

    desktop = Atspi.get_desktop(0)
    app, = [item for item in view.children(desktop) if item.get_name() == "app.py"]
    view.check_process(app)
    invite = view.transfer(desktop, 1, "")
    _, address = view.endpoint(invite, 1)
    port = int(address.split(":")[1])
    fd, inode = _checked_socket(app.get_process_id(), port)

    def active():
        return os.readlink(fd) == inode

    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
        udp.bind((PHONE, 0))
        udp.connect((PHONE, port))
        if not active():
            raise ValueError
        sys.stdout.buffer.write(invite.encode("ascii"))
        sys.stdout.buffer.flush()
        _pump(udp, sys.stdin.fileno(), sys.stdout.fileno(), active, handset=True)
