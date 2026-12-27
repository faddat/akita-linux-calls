# SPDX-License-Identifier: GPL-2.0-only
"""Read-only macOS NCM checks for one explicitly selected RAM lab interface."""

from ipaddress import IPv4Address, IPv4Network
import re
import socket


def require(condition, message):
    if not condition:
        raise ValueError(message)


def require_adapter(registry: str, device: str, iface: str) -> None:
    """Match fields on their own IORegistry nodes. Do not log the registry."""
    headers = list(re.finditer(r"^([ |]*)\+-o (.+?)\s+<class (\w+)\b.*$", registry, re.M))

    def props(index, key):
        start = headers[index].end()
        end = headers[index + 1].start() if index + 1 < len(headers) else len(registry)
        return re.findall(r'^[ |]*"' + key + r'"[ \t]*=[ \t]*(.+?)\s*$', registry[start:end], re.M)

    def children(index):
        depth = len(headers[index][1])
        for child in range(index + 1, len(headers)):
            if len(headers[child][1]) <= depth:
                break
            yield child

    matches = []
    for i, header in enumerate(headers):
        if header[3] != "IOUSBHostDevice":
            continue
        if props(i, "idVendor") == [str(0x1D6B)] and props(i, "idProduct") == [str(0x0104)]:
            matches.append(i)
    require(len(matches) == 1, "Expected one USB RAM lab gadget")
    root = matches[0]
    require(props(root, "USB Product Name") == [f'"{device} RAM lab"'], "USB RAM lab product mismatch")
    require(not any(headers[i][3] == "IOUSBHostDevice" for i in children(root)), "Nested USB device")
    data = [i for i in children(root) if headers[i][3] == "AppleUSBNCMData"]
    ports = [i for i in children(root) if headers[i][3] == "IOEthernetInterface"]
    require(len(data) == len(ports) == 1 and ports[0] in children(data[0]),
            "Expected one Ethernet interface below AppleUSBNCMData")
    port = ports[0]
    require(re.fullmatch(r"en[0-9]+", iface) and headers[port][2] == iface
            and props(port, "BSD Name") == [f'"{iface}"'], "USB adapter does not match selected interface")


def destination(value: str) -> IPv4Network:
    # Darwin netstat abbreviates a network such as 169.254.0.0/16 to 169.254.
    address, slash, prefix = value.partition("/")
    parts = address.split(".")
    prefix = prefix if slash else str(len(parts) * 8)
    require(re.fullmatch("[0-9]{1,2}", prefix), "Invalid link-local prefix")
    try:
        return IPv4Network((".".join(parts + ["0"] * (4 - len(parts))), int(prefix)))
    except ValueError:
        raise ValueError("Invalid link-local destination") from None


def require_routes(table: str, iface: str, index: int, remote: str) -> None:
    peer = IPv4Address(remote)
    link = f"link#{index}"
    direct, scoped, other_cover, hosts = 0, False, False, 0
    for row in map(str.split, table.splitlines()):
        if not row:
            continue
        dest = row[0]
        if dest in ("default", "0.0.0.0/0", "::/0"):
            require(iface not in row, "Default route on USB adapter")
            continue
        if not dest.startswith("169.254"):
            continue
        require(len(row) >= 4, "Incomplete link-local route")
        _, gateway, flags, name = row[:4]
        network = destination(dest)
        if peer not in network:
            continue
        require("U" in flags and not set("GRB").intersection(flags), "Indirect or unusable route to USB peer")
        if network.prefixlen == 16:
            if name != iface:
                # macOS can also show an unscoped /16 on the primary interface.
                require("I" not in flags and re.fullmatch(r"link#[1-9][0-9]*", gateway)
                        and gateway != link and not other_cover, "Competing link-local routes")
                other_cover = True
                continue
            require(gateway == link, "Wrong interface index on USB route")
            direct += 1
            scoped = "I" in flags
        else:
            require(network.prefixlen == 32 and name == iface and
                    (gateway == link or re.fullmatch(r"[a-fA-F0-9]{1,2}(:[a-fA-F0-9]{1,2}){5}", gateway)),
                    "Ambiguous route to USB peer")
            hosts += 1
    require(direct == 1 and (not other_cover or scoped) and hosts <= 1, "Expected one direct USB route")


def verify(iface, device, source, remote, config, output):
    """Use IORegistry and the routing table, without opening a raw routing socket."""
    flags = re.search(r"<([^>]+)>", config.splitlines()[0])
    require(flags and {"UP", "RUNNING"} <= set(flags[1].split(","))
            and re.findall(r"^\s*status: (\S+)", config, re.M) == ["active"],
            "USB network adapter is inactive")
    require(len(re.findall(r"^[ \t]+inet[ \t]+", config, re.M)) == 1 and
            re.findall(r"^[ \t]+inet[ \t]+(\S+)\s+netmask\s+(\S+)", config, re.M) == [(source, "0xffff0000")],
            "Expected one IPv4 address with a /16 mask on the USB adapter")
    registry = output("/usr/sbin/ioreg", "-r", "-c", "IOUSBHostDevice", "-l", "-w", "0")
    require_adapter(registry, device, iface)
    index = socket.if_nametoindex(iface)
    require(index > 0, "Missing USB network interface index")
    require_routes(output("/usr/sbin/netstat", "-rn"), iface, index, remote)
    # UDP connect selects a local endpoint. No datagram is sent.
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.bind((source, 0))
        probe.connect((remote, 2222))
        require(probe.getsockname()[0] == source, "Unexpected UDP source")
