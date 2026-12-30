# SPDX-License-Identifier: GPL-2.0-only
"""Akita Wi-Fi seat client. All service and NetworkManager work runs off GTK."""

from dataclasses import dataclass
import ipaddress
import os
import re
import socket
import stat
import struct
import time


SOCKET = "/run/akita-wlan.sock"
TIMEOUTS = {"STATUS": 8, "ENABLE": 135, "STOP": 55}
NM = "org.freedesktop.NetworkManager"
ROOT = "/org/freedesktop/NetworkManager"
DEVICE = NM + ".Device"
WIRELESS = DEVICE + ".Wireless"
ACTIVE = NM + ".Connection.Active"
PROPERTIES = "org.freedesktop.DBus.Properties"
INTERFACE = "wlp1s0"
CHAT_NETWORKS = tuple(map(ipaddress.IPv4Network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))


def require(ok):
    if not ok:
        raise ValueError("Wi-Fi check failed")


def handset():
    # The compact root pins handset to uid and gid 1000.
    return os.getuid() == os.geteuid() == os.getgid() == os.getegid() == 1000


def service(command):
    """Exactly one command per root-authenticated connection, with a total deadline."""
    require(command in TIMEOUTS and handset())
    meta = os.lstat(SOCKET)
    require(stat.S_ISSOCK(meta.st_mode) and meta.st_uid == 0 and meta.st_gid == 1000
            and stat.S_IMODE(meta.st_mode) == 0o660)
    deadline = time.monotonic() + TIMEOUTS[command]
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as channel:
        channel.settimeout(3)
        channel.connect(SOCKET)
        peer = channel.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
        require(struct.unpack("3i", peer)[1] == 0)
        channel.sendall((command + "\n").encode("ascii"))
        channel.shutdown(socket.SHUT_WR)
        data = b""
        while True:
            remaining = deadline - time.monotonic()
            require(remaining > 0 and len(data) <= 10)
            channel.settimeout(remaining)
            chunk = channel.recv(11 - len(data))
            if not chunk:
                break
            data += chunk
    require(data in (b"OFF\n", b"ON\n", b"CONNECTED\n"))
    state = data[:-1].decode("ascii")
    require(command != "STOP" or state == "OFF")
    require(command != "ENABLE" or state != "OFF")
    return state


def valid_password(value):
    return isinstance(value, str) and bool(re.fullmatch(r"[\x20-\x7e]{8,63}|[0-9A-Fa-f]{64}", value))


def supports_direct_chat(address):
    """Mirror the Mobile Chat picker without restricting which leases Wi-Fi accepts."""
    try:
        ip = ipaddress.IPv4Address(address)
    except ValueError:
        return False
    # Python's is_private also includes ranges outside RFC 1918. Chat accepts
    # RFC 1918 and the usable part of IPv4 link-local, excluding both end /24s.
    return (any(ip in network for network in CHAT_NETWORKS)
            or (ip.is_link_local and 1 <= ip.packed[2] <= 254))


@dataclass(frozen=True, repr=False)
class Network:
    path: str
    ssid: bytes
    bssid: bytes
    strength: int
    frequency: int

    @property
    def name(self):
        return self.ssid.decode("utf-8")

    @property
    def mac(self):
        return self.bssid.hex(":").upper()


@dataclass(frozen=True, repr=False)
class View:
    state: str
    networks: tuple = ()
    address: str = ""
    problem: str = ""


def nearby(path, fields, now):
    """Only fresh, named infrastructure APs supporting WPA2 Personal and CCMP."""
    try:
        require(re.fullmatch(ROOT + r"/AccessPoint/[0-9]+", path))
        raw = fields["Ssid"]
        require(isinstance(raw, (list, bytes)) and 1 <= len(raw) <= 32)
        ssid = bytes(raw)
        text = ssid.decode("utf-8")
        require(text.isprintable() and text == text.strip())
        hardware = fields["HwAddress"]
        require(re.fullmatch(r"([0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}", hardware))
        bssid = bytes.fromhex(hardware.replace(":", ""))
        require(bssid != bytes(6) and not bssid[0] & 1)
        require(fields["Mode"] == 2 and fields["Flags"] & 1)
        # RSN pairwise CCMP, group CCMP and PSK. A WPA2/3 transition AP
        # may advertise SAE too. Never select open, enterprise or SAE-only.
        rsn = fields["RsnFlags"]
        require(rsn & 0x188 == 0x188 and not rsn & ~0x5FF)
        require(fields["LastSeen"] >= 0 and 0 <= now - fields["LastSeen"] <= 60)
        require(0 <= fields["Strength"] <= 100 and 2400 <= fields["Frequency"] < 5925)
        return Network(path, ssid, bssid, fields["Strength"], fields["Frequency"])
    except (KeyError, ValueError, TypeError):
        return None


def connection(network, password, variant):
    """Build only the volatile user profile submitted directly to NetworkManager."""
    require(valid_password(password))
    return {
        "connection": {
            "type": variant("s", "802-11-wireless"),
            "id": variant("s", "Mobile Wi-Fi"),
            "interface-name": variant("s", INTERFACE),
            "permissions": variant("as", ["user:handset:"]),
            "autoconnect": variant("b", False),
        },
        "802-11-wireless": {
            "mode": variant("s", "infrastructure"),
            "ssid": variant("ay", list(network.ssid)),
            "bssid": variant("ay", list(network.bssid)),
        },
        "802-11-wireless-security": {
            "key-mgmt": variant("s", "wpa-psk"),
            "proto": variant("as", ["rsn"]),
            "pairwise": variant("as", ["ccmp"]),
            "group": variant("as", ["ccmp"]),
            "psk": variant("s", password),
        },
        "ipv4": {
            "method": variant("s", "auto"),
            "may-fail": variant("b", False),
            "ignore-auto-dns": variant("b", False),
            "dhcp-send-hostname": variant("b", False),
        },
        "ipv6": {"method": variant("s", "disabled")},
    }


class Manager:
    def __init__(self):
        require(handset())
        from gi.repository import Gio, GLib
        self.gio, self.V = Gio, GLib.Variant
        self.bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
        self.device, = self.call(ROOT, NM, "GetDeviceByIpIface", self.V("(s)", (INTERFACE,)))
        device = self.properties(self.device, DEVICE)
        require(device["Interface"] == INTERFACE and device["DeviceType"] == 2 and device["Managed"])

    def call(self, path, interface, method, parameters=None, timeout=3000):
        # A stale UI must not cause the system bus to start a stopped service.
        result = self.bus.call_sync(NM, path, interface, method, parameters, None,
                                    self.gio.DBusCallFlags.NO_AUTO_START, timeout, None)
        return result.unpack()

    def properties(self, path, interface):
        return self.call(path, PROPERTIES, "GetAll", self.V("(s)", (interface,)))[0]

    def get(self, path, interface, name):
        return self.call(path, PROPERTIES, "Get", self.V("(ss)", (interface, name)))[0]

    def access_point(self, path):
        fields = self.properties(path, NM + ".AccessPoint")
        return nearby(path, fields, time.clock_gettime(time.CLOCK_BOOTTIME))

    def networks(self, scan):
        if scan:
            last = self.get(self.device, WIRELESS, "LastScan")
            self.call(self.device, WIRELESS, "RequestScan", self.V("(a{sv})", ({},)))
            deadline = time.monotonic() + 15
            while self.get(self.device, WIRELESS, "LastScan") <= last:
                require(time.monotonic() < deadline)
                time.sleep(0.35)
        paths, = self.call(self.device, WIRELESS, "GetAllAccessPoints")
        deadline = time.monotonic() + 8
        choices = {}
        for path in paths[:128]:
            if time.monotonic() >= deadline:
                break
            try:
                ap = self.access_point(path)
            except Exception:
                continue  # APs vanish while the list is being read.
            if ap:
                choices[(ap.ssid, ap.bssid)] = ap
        return tuple(sorted(choices.values(), key=lambda ap: (-ap.strength, ap.ssid, ap.bssid)))[:48]

    def activate(self, selected, password):
        require(self.get(self.device, DEVICE, "State") == 30)
        paths, = self.call(self.device, WIRELESS, "GetAllAccessPoints")
        require(selected.path in paths)
        current = self.access_point(selected.path)
        require(current and current.ssid == selected.ssid and current.bssid == selected.bssid)
        settings = connection(current, password, self.V)
        options = {"persist": self.V("s", "volatile")}
        request = self.V("(a{sa{sv}}ooa{sv})", (settings, self.device, current.path, options))
        _, active, _ = self.call(ROOT, NM, "AddAndActivateConnection2", request, timeout=12000)
        require(re.fullmatch(ROOT + r"/ActiveConnection/[0-9]+", active))
        return active

    def address(self):
        if self.get(self.device, DEVICE, "State") != 100:
            return ""
        ip_config = self.get(self.device, DEVICE, "Ip4Config")
        if ip_config == "/":
            return ""
        for info in self.get(ip_config, NM + ".IP4Config", "AddressData"):
            ip = ipaddress.IPv4Address(info["address"])
            if not (ip.is_loopback or ip.is_multicast or ip.is_unspecified):
                return str(ip)
        return ""

    def wait_connected(self, active):
        deadline = time.monotonic() + 55
        while time.monotonic() < deadline:
            state = self.get(active, ACTIVE, "State")
            require(state in (0, 1, 2))
            if state == 2 and self.get(self.device, DEVICE, "ActiveConnection") == active:
                address = self.address()
                if address:
                    return address
            time.sleep(0.5)
        self.call(ROOT, NM, "DeactivateConnection", self.V("(o)", (active,)))
        raise TimeoutError


def perform(action, selected=None, secret=None):
    """Worker entry. Return fixed errors only and discard the one-use password."""
    state = None
    try:
        require(action in (*TIMEOUTS, "SCAN", "JOIN"))
        state = service(action if action in TIMEOUTS else "STATUS")
        if state == "OFF":
            return View(state)
        manager = Manager()
        if state == "CONNECTED":
            return View(state, address=manager.address())
        if action == "JOIN":
            active = manager.activate(selected, secret.pop())
            address = manager.wait_connected(active)
            require(service("STATUS") == "CONNECTED")
            return View("CONNECTED", address=address)
        return View("ON", networks=manager.networks(action == "SCAN"))
    except Exception:
        # Neither GLib.Error text nor a malformed AP belongs in the UI or logs.
        if state is None:
            return View("ERROR", problem="service")
        if action in ("SCAN", "JOIN"):
            try:
                state = service("STATUS")
            except Exception:
                return View("ERROR", problem="service")
        return View(state, problem="join" if action == "JOIN" else "scan")
    finally:
        if secret is not None:
            secret.clear()
