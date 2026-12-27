#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Call a pinned Iroh peer on one directly attached private Linux LAN."""

import argparse
from dataclasses import dataclass
from ipaddress import IPv4Address, IPv4Network
import json
import re
import subprocess
import sys


PRIVATE = tuple(map(IPv4Network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))
PORT = 7777


def private_address(text):
    address = IPv4Address(text)
    if not any(address in subnet for subnet in PRIVATE):
        raise argparse.ArgumentTypeError("Expected an RFC 1918 IPv4 address")
    return address


def arguments(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--binary", required=True, help="Path to akita-iroh")
    parser.add_argument("--key", required=True, help="Path to this user's secret key file")
    parser.add_argument("--peer-id", required=True, help="Verified public ID of the other endpoint")
    parser.add_argument("--bind", type=private_address, required=True, metavar="LOCAL_IPV4")
    parser.add_argument("--peer-addr", type=private_address, required=True, metavar="PEER_IPV4")
    parser.add_argument("--card", type=int, required=True, choices=range(32), metavar="INDEX",
                        help="USB headset ALSA card index (0 to 31)")
    args = parser.parse_args(argv)
    if not args.binary or not args.key:
        parser.error("Specify both the helper and the key file")
    if not re.fullmatch("[0-9a-fA-F]{64}", args.peer_id):
        parser.error("Expected a 64-digit hexadecimal peer ID")
    args.peer_id = args.peer_id.lower()
    if args.bind == args.peer_addr:
        parser.error("Choose two different LAN addresses")
    return args


def _ip(*args):
    """Query the local kernel only. Never probe the remote endpoint."""
    try:
        result = subprocess.run(["ip", "-j", "-4", *args], check=True, timeout=2,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        rows = json.loads(result.stdout)
        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
            raise ValueError
        return rows
    except (OSError, subprocess.SubprocessError, ValueError, RecursionError):
        raise OSError("Cannot verify this Linux LAN using iproute2") from None


def interface_for(bind, peer):
    """Require two host addresses on the same local prefix and a direct route."""
    matches = []
    for link in _ip("address", "show"):
        addresses = link.get("addr_info", [])
        if not isinstance(addresses, list) or not all(isinstance(addr, dict) for addr in addresses):
            raise OSError("Invalid local address information")
        for addr in addresses:
            if addr.get("family") != "inet":
                continue
            if addr.get("local") == str(peer):
                raise OSError("The peer address belongs to this machine")
            if addr.get("local") == str(bind):
                matches.append((link, addr))
    if len(matches) != 1:
        raise OSError("The bind address must belong to exactly one local interface")
    link, addr = matches[0]
    flags = link.get("flags", [])
    if (not isinstance(flags, list) or not all(isinstance(flag, str) for flag in flags)
            or type(link.get("ifindex")) is not int or not isinstance(link.get("ifname"), str)):
        raise OSError("Invalid LAN interface information")
    flags = set(flags)
    if not link.get("ifname") or "UP" not in flags or flags & {"LOOPBACK", "POINTOPOINT", "NO-CARRIER"}:
        raise OSError("Choose a connected LAN interface")
    prefix = addr.get("prefixlen")
    if type(prefix) is not int or not 1 <= prefix <= 30:
        raise OSError("Choose a LAN subnet with usable host addresses")
    network = IPv4Network((bind, prefix), strict=False)
    if peer not in network or not any(network.subnet_of(subnet) for subnet in PRIVATE):
        raise OSError("Both endpoints must be on one private subnet")
    for address in (bind, peer):
        if address in (network.network_address, network.broadcast_address) or str(address) == addr.get("broadcast"):
            raise OSError("Network and broadcast addresses are not valid endpoints")

    routes = _ip("route", "get", str(peer), "from", str(bind))
    if len(routes) != 1:
        raise OSError("Expected a single direct route")
    route = routes[0]
    if (route.get("dev") != link["ifname"] or route.get("type", "unicast") != "unicast"
            or route.get("dst") not in (str(peer), f"{peer}/32")
            or route.get("from", str(bind)) not in (str(bind), f"{bind}/32")
            or any(field in route for field in ("gateway", "via", "nexthops", "encap"))):
        raise OSError("The peer must be reachable directly on the selected interface")
    return link["ifname"], link.get("ifindex")


@dataclass(frozen=True)
class Lan:
    bind: IPv4Address
    peer_addr: IPv4Address
    peer_id: str
    card: int
    interface: tuple

    @property
    def display_id(self):
        groups = [self.peer_id[i:i + 4] for i in range(0, 64, 4)]
        return "\n".join("  ".join(groups[i:i + 4]) for i in range(0, 16, 4))

    def verify(self):
        if interface_for(self.bind, self.peer_addr) != self.interface:
            raise OSError("The LAN interface changed")


def confirm(lan):
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise ValueError("Run this command in an interactive terminal to confirm headset use")
    print(f"Local {lan.bind} on {lan.interface[0]}   ·   Peer {lan.peer_addr}   ·   UDP {PORT}")
    print("Compare the full public ID with the other person before continuing.")
    print(lan.display_id)
    print(f"USB headset card {lan.card} will play and send live audio after answer.")
    print("Start at low volume. Mute sends silence while capture stays open.")
    print("No emergency service.")
    try:
        return input("Type START to enable calls or press Enter to cancel. ") == "START"
    except (EOFError, KeyboardInterrupt):
        return False


def launch(args, *, voice_factory=None, journal_peer="lan"):
    network = interface_for(args.bind, args.peer_addr)
    lan = Lan(args.bind, args.peer_addr, args.peer_id, args.card, network)
    # Only offline fixtures supply their own voice worker. The CLI never does.
    if voice_factory is None:
        if not confirm(lan):
            return 1
        from headset import headset_factory
        voice_factory = headset_factory(lan.card)

    from app import Dialer

    def open_voice(on_packet, on_error):
        # The route can change between dialing and the far end answering.
        lan.verify()
        return voice_factory(on_packet, on_error)

    command = [args.binary, "run", "--key", args.key, "--peer-id", lan.peer_id,
               "--bind", f"{lan.bind}:{PORT}", "--peer-addr", f"{lan.peer_addr}:{PORT}"]
    app = Dialer(journal_peer, command, voice_factory=open_voice, lan=lan)
    return app.run([sys.argv[0]])


def main():
    try:
        return launch(arguments())
    except (OSError, ValueError) as exc:
        print(f"Cannot start Iroh Calls. {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
