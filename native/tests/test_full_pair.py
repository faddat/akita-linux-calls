# SPDX-License-Identifier: GPL-2.0-only
"""Synthetic full desktop QEMU pair fixtures. No host network or guest access."""
from contextlib import redirect_stderr, redirect_stdout
import io
from pathlib import Path
import stat
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from apps import full_pair as pair  # noqa: E402


BOARD = "/proc/device-tree/compatible"
CMD = "/proc/cmdline"
ROUTE = "/proc/net/route"
FIB = "/proc/net/fib_trie"
V6 = "/proc/net/ipv6_route"
V6_ADDR = "/proc/net/if_inet6"
ZERO = "0" * 32


def files(peer):
    ctl = f"fe80000000000000505400fffeab220{peer}"
    lan = f"fe80000000000000505400fffeaa770{peer}"
    leaves = (b"  +-- 0.0.0.0/1 2 0 2\n"
              b" |-- 10.0.2.0\n    /24 link UNICAST\n |-- 10.0.2.15\n    /32 host LOCAL\n"
              b" |-- 10.0.2.255\n    /32 link BROADCAST\n |-- 10.77.0.0\n    /24 link UNICAST\n"
              + f" |-- 10.77.0.{peer}\n    /32 host LOCAL\n".encode()
              + b" |-- 10.77.0.255\n    /32 link BROADCAST\n"
              b" |-- 127.0.0.0\n    /8 host LOCAL\n |-- 127.0.0.1\n    /32 host LOCAL\n"
              b" |-- 127.255.255.255\n    /32 link BROADCAST\n")
    return {
        "/run/akita-full-pair": b"virt eth0 10.0.2.15\n",
        BOARD: b"linux,dummy-virt\0",
        CMD: (f"console=ttyAMA0 rdinit=/init akita.lab=virt akita.peer={peer} net.ifnames=0 "
              "panic=0 akita.panel=portrait\n").encode(),
        "/sys/class/net/eth0/address": f"52:54:00:ab:22:0{peer}\n".encode(),
        "/sys/class/net/eth1/address": f"52:54:00:aa:77:0{peer}\n".encode(),
        "/sys/class/net/eth0/carrier": b"1\n",
        "/sys/class/net/eth1/carrier": b"1\n",
        "/proc/sys/net/ipv4/ip_forward": b"0\n",
        "/proc/sys/net/ipv6/conf/all/forwarding": b"0\n",
        ROUTE: (b"Iface Destination Gateway Flags RefCnt Use Metric Mask MTU Window IRTT\n"
                b"eth1 00004D0A 00000000 0001 0 0 0 00FFFFFF 0 0 0\n"
                b"eth0 0002000A 00000000 0001 0 0 0 00FFFFFF 0 0 0\n"),
        FIB: b"Main:\n" + leaves + b"Local:\n" + leaves,
        V6_ADDR: (f"{ZERO[:-1]}1 01 80 10 80 lo\n{ctl} 02 40 20 80 eth0\n"
                  f"{lan} 03 40 20 80 eth1\n").encode(),
        V6: (f"{ZERO} 00 {ZERO} 00 {ZERO} ffffffff 00000001 00000000 00200200 lo\n"
             f"{ZERO[:-1]}1 80 {ZERO} 00 {ZERO} 00000000 00000001 00000000 80200001 lo\n"
             f"fe80{ZERO[4:]} 40 {ZERO} 00 {ZERO} 00000100 00000001 00000000 00000001 eth0\n"
             f"fe80{ZERO[4:]} 40 {ZERO} 00 {ZERO} 00000100 00000003 00000000 00000001 eth1\n"
             f"ff{ZERO[2:]} 08 {ZERO} 00 {ZERO} 00000100 00000002 00000000 00000001 eth0\n"
             f"ff{ZERO[2:]} 08 {ZERO} 00 {ZERO} 00000100 00000001 00000000 00000001 eth1\n"
             f"{ZERO} 00 {ZERO} 00 {ZERO} ffffffff 00000001 00000000 00200200 lo\n"
             f"{ctl} 80 {ZERO} 00 {ZERO} 00000000 00000001 00000000 80200001 eth0\n"
             f"{lan} 80 {ZERO} 00 {ZERO} 00000000 00000001 00000000 80200001 eth1\n").encode(),
    }


class FullPair(unittest.TestCase):
    def setUp(self):
        self.nodes = files(1)
        self.info = SimpleNamespace(st_uid=0, st_gid=0, st_nlink=1, st_mode=stat.S_IFREG | 0o444)
        self.enterContext(patch.object(pair.os, "getuid", return_value=1000))
        self.euid = self.enterContext(patch.object(pair.os, "geteuid", return_value=1000))
        self.marker = self.enterContext(patch.object(pair.os, "lstat", return_value=self.info))
        self.net = self.enterContext(patch.object(pair.os, "listdir", return_value=["eth1", "lo", "eth0"]))
        self.driver = self.enterContext(patch.object(pair.os, "readlink", return_value="../drivers/virtio_net"))
        self.read = self.enterContext(patch.object(pair, "_read", side_effect=lambda p, *_: self.nodes[p]))

    def refuse(self, path, data):
        with patch.dict(self.nodes, {path: data}), self.assertRaises(ValueError):
            pair.check_link("10.77.0.1")

    def test_only_the_peer_lan_address_is_allowed(self):
        for peer in (1, 2):
            self.nodes = files(peer)
            self.assertEqual(pair.check_link(f"10.77.0.{peer}"), peer)
            for bad in (None, 1, b"10.77.0.1", "10.77.0.01", "10.0.2.15", "127.0.0.1",
                        "10.77.0.3", "10.77.0.1:7788", f"10.77.0.{3-peer}"):
                with self.subTest(peer=peer, address=bad), self.assertRaises(ValueError):
                    pair.check_link(bad)

    def test_require_opt_in_and_specific_boot_profile(self):
        for key, value in (("st_uid", 1000), ("st_gid", 1000), ("st_nlink", 2),
                           ("st_mode", stat.S_IFREG | 0o644), ("st_mode", stat.S_IFLNK | 0o444)):
            with patch.object(self.info, key, value), self.assertRaises(ValueError):
                pair.check_link("10.77.0.1")
        self.refuse(pair.MARKER, b"akita usb0 169.254.42.1\n")
        self.refuse(BOARD, b"google,zuma-akita\0linux,dummy-virt\0")
        self.refuse(CMD, files(2)[CMD])
        self.refuse(CMD, self.nodes[CMD].replace(b"rdinit=/init", b""))
        self.refuse(CMD, self.nodes[CMD].replace(b"panic=0", b""))
        self.refuse(CMD, self.nodes[CMD].replace(b"akita.panel=portrait", b""))
        for extra in (b" --", b" akita.peer=1", b" akita.lab=virt", b" ip=dhcp"):
            self.refuse(CMD, self.nodes[CMD] + extra)
        self.euid.return_value = 0
        with self.assertRaises(ValueError):
            pair.check_link("10.77.0.1")

    def test_refuse_extra_or_wrong_interfaces_and_forwarding(self):
        for interfaces in (["lo", "eth0"], ["lo", "eth0", "eth1", "wlan0"], ["lo", "usb0", "eth1"]):
            self.net.return_value = interfaces
            with self.assertRaises(ValueError):
                pair.check_link("10.77.0.1")
        self.net.return_value = ["lo", "eth0", "eth1"]
        for dev in ("eth0", "eth1"):
            addr = f"/sys/class/net/{dev}/address"
            self.refuse(addr, files(2)[addr])
            self.refuse(f"/sys/class/net/{dev}/carrier", b"0\n")
        self.refuse("/proc/sys/net/ipv4/ip_forward", b"1\n")
        self.refuse("/proc/sys/net/ipv6/conf/all/forwarding", b"1\n")
        self.driver.return_value = "../drivers/cdc_ncm"
        with self.assertRaises(ValueError):
            pair.check_link("10.77.0.1")

    def test_refuse_unexpected_routes_on_either_interface(self):
        for old, new in ((b"00000000", b"01004D0A"), (b"00004D0A", b"00000000"),
                         (b"eth1", b"eth0"), (b"00FFFFFF", b"0000FFFF")):
            self.refuse(ROUTE, self.nodes[ROUTE].replace(old, new))
        self.refuse(ROUTE, self.nodes[ROUTE] + b"eth0 00000000 0202000A 0003 0 0 0 00000000 0 0 0\n")
        self.refuse(FIB, files(2)[FIB])
        self.refuse(FIB, self.nodes[FIB].replace(b"10.0.2.15", b"10.0.2.2"))
        self.refuse(FIB, self.nodes[FIB] + b"|-- 0.0.0.0\n  /0 universe UNICAST\n")
        self.refuse(FIB, self.nodes[FIB] + b"|-- 10.77.0.9\n  /32 host LOCAL\n")
        self.refuse(V6_ADDR, files(2)[V6_ADDR])
        self.refuse(V6_ADDR, self.nodes[V6_ADDR].replace(b"40 20 80", b"40 20 c0"))
        self.refuse(V6, self.nodes[V6].replace(b"00200200", b"00000001"))
        self.refuse(V6, self.nodes[V6].replace(b"fe80", b"2001"))
        self.refuse(V6, self.nodes[V6].replace(b" 00 0000", b" 00 0001"))

    def test_refuse_missing_tables_and_accept_variable_ipv6_reference_counts(self):
        self.refuse(FIB, self.nodes[FIB].split(b"Local:")[0])
        self.refuse(ROUTE, b"")
        self.refuse(V6_ADDR, b"")
        self.refuse(V6, b"")
        self.nodes[V6] = self.nodes[V6].replace(b" 00000001 00000000 ", b" 00000009 00000000 ")
        self.assertEqual(pair.check_link("10.77.0.1"), 1)

    def test_io_errors_are_private_and_fail_closed(self):
        self.read.side_effect = PermissionError("fixture details")
        log = io.StringIO()
        with redirect_stdout(log), redirect_stderr(log), self.assertRaises(ValueError) as exc:
            pair.check_link("10.77.0.1")
        self.assertEqual(log.getvalue(), "")
        self.assertNotIn("fixture", str(exc.exception))
