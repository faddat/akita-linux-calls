# SPDX-License-Identifier: GPL-2.0-only
"""Read-only link guard for the full desktop's opt-in silent QEMU pair."""
import os
import stat


MARKER = "/run/akita-full-pair"
NET = "/sys/class/net"
ZERO = b"0" * 32
LOOP = ZERO[:-1] + b"1"


def _require(ok):
    if not ok:
        raise ValueError


def _read(path, limit=4096):
    with open(path, "rb") as source:
        data = source.read(limit + 1)
    _require(len(data) <= limit)
    return data


def _ipv4(local):
    # Only the two directly connected /24s. There is no gateway or host route.
    rows = [line.split() for line in _read("/proc/net/route").splitlines()]
    _require(len(rows) == 3 and rows[0][:2] == [b"Iface", b"Destination"])
    suffix = b"00000000 0001 0 0 0 00FFFFFF 0 0 0".split()
    _require(sorted(rows[1:]) == [[b"eth0", b"0002000A", *suffix], [b"eth1", b"00004D0A", *suffix]])

    # The lab kernel exposes the same connected and local routes in both
    # trees. Branch shapes vary with the peer's address. Check each leaf.
    host = b"/32 host LOCAL"
    link = b"/24 link UNICAST"
    expected = {(b"127.0.0.0", b"/8 host LOCAL"), (b"127.0.0.1", host), (b"10.0.2.15", host), (local, host),
                (b"10.0.2.0", link), (b"10.77.0.0", link)}
    for address in (b"127.255.255.255", b"10.0.2.255", b"10.77.0.255"):
        expected.add((address, b"/32 link BROADCAST"))
    tables = {}
    table = leaf = None
    for row in _read("/proc/net/fib_trie", 16384).splitlines():
        row = row.strip()
        if row in (b"Main:", b"Local:"):
            _require(row not in tables and leaf is None)
            table = tables[row] = set()
        elif row.startswith(b"|-- "):
            _require(leaf is None)
            leaf = row[4:]
        elif row.startswith(b"/"):
            _require(table is not None and (leaf, row) in expected and (leaf, row) not in table)
            table.add((leaf, row))
            leaf = None
        else:
            _require(leaf is None and row.startswith(b"+-- "))
    _require(leaf is None and tables == {b"Main:": expected, b"Local:": expected})


def _ipv6(peer):
    # Unlike the compact profile, both virtio interfaces can have an IPv6
    # link-local address derived from their fixed MAC. Neither has a router.
    hosts = {b"lo": LOOP, b"eth0": f"fe80000000000000505400fffeab220{peer}".encode(),
             b"eth1": f"fe80000000000000505400fffeaa770{peer}".encode()}
    assigned = []
    for row in _read("/proc/net/if_inet6").splitlines():
        fields = row.split()
        _require(len(fields) == 6)
        dev = fields[-1]
        _require(fields[0] == hosts.get(dev))
        _require(fields[2:5] == ([b"80", b"10", b"80"] if dev == b"lo" else [b"40", b"20", b"80"]))
        assigned.append(dev)
    _require(sorted(assigned) == sorted(hosts))

    # Ignore volatile reference and use counts. Require exact destinations,
    # metrics, flags, interfaces and no source selector or gateway. The two
    # /0 entries are unreachable kernel sentinels, never usable defaults.
    expected = [(ZERO, b"00", b"ffffffff", b"00200200", b"lo")] * 2
    for dev, address in hosts.items():
        expected.append((address, b"80", b"00000000", b"80200001", dev))
        if dev != b"lo":
            expected.append((b"fe80" + ZERO[4:], b"40", b"00000100", b"00000001", dev))
            expected.append((b"ff" + ZERO[2:], b"08", b"00000100", b"00000001", dev))
    routes = []
    for row in _read("/proc/net/ipv6_route").splitlines():
        fields = row.split()
        _require(len(fields) == 10 and fields[2:5] == [ZERO, b"00", ZERO])
        routes.append((fields[0], fields[1], fields[5], fields[8], fields[9]))
    _require(sorted(routes) == sorted(expected))


def check_link(address):
    """Validate the handset's current isolated two-NIC layout without probing the LAN."""
    try:
        _require(type(address) is str and address in ("10.77.0.1", "10.77.0.2"))
        peer = int(address[-1])
        _require(os.getuid() == os.geteuid() == 1000)
        # Root checks /run/akita/transport before creating this readable marker.
        # The handset has no access to /run/akita or the SSH material inside.
        info = os.lstat(MARKER)
        _require(info.st_mode == stat.S_IFREG | 0o444 and info.st_uid == info.st_gid == 0
                 and info.st_nlink == 1 and _read(MARKER) == b"virt eth0 10.0.2.15\n")
        _require(_read("/proc/device-tree/compatible") == b"linux,dummy-virt\0")
        expected = (f"console=ttyAMA0 rdinit=/init akita.lab=virt akita.peer={peer} "
                    "net.ifnames=0 panic=0 akita.panel=portrait").encode()
        _require(_read("/proc/cmdline").split() == expected.split())
        _require(set(os.listdir(NET)) == {"lo", "eth0", "eth1"})
        for dev, suffix in (("eth0", "ab:22"), ("eth1", "aa:77")):
            path = f"{NET}/{dev}"
            _require(os.path.basename(os.readlink(path + "/device/driver")) == "virtio_net")
            _require(_read(path + "/address") == f"52:54:00:{suffix}:0{peer}\n".encode())
            _require(_read(path + "/carrier") == b"1\n")
        _require(_read("/proc/sys/net/ipv4/ip_forward") == b"0\n")
        _require(_read("/proc/sys/net/ipv6/conf/all/forwarding") == b"0\n")
        _ipv4(address.encode())
        _ipv6(peer)
        return peer
    except (OSError, ValueError):
        raise ValueError("Full desktop pair unavailable") from None
