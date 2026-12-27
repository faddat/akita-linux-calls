#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Check private board inputs. Optional USB operations require a running lab kernel."""
from __future__ import annotations

import argparse
import hashlib
from ipaddress import IPv4Address
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
from typing import NamedTuple

if __package__:
    from .board_check import matches_release, verify_board
else:
    from board_check import matches_release, verify_board


class Profile(NamedTuple):
    local: str
    remote: str
    alias: str
    compatible: str


PROFILES = {
    "akita": Profile("169.254.42.2", "169.254.42.1", "akita-private-board", "google,zuma-akita"),
    "komodo": Profile("169.254.43.2", "169.254.43.1", "komodo-private-board", "google,zumapro-komodo"),
    "husky": Profile("169.254.44.2", "169.254.44.1", "husky-private-board", "google,zuma-husky"),
}
LOCAL, REMOTE, ALIAS, _ = PROFILES["akita"]  # Existing Akita receiver fixtures.


# Both SSH servers use the same pinned host identity. Upload and report modes
# perform only the read-only checks below after boot. Starting Phosh is opt-in.
def report_for(device: str) -> str:
    profile = PROFILES[device]
    others = " ".join(p.compatible for name, p in PROFILES.items() if name != device)
    return rf"""
set -eu
test "$(cat /run/akita/transport)" = '{device} usb0 {profile.remote}'
compat=$(tr '\000' '\n' </proc/device-tree/compatible)
printf '%s\n' "$compat" | grep -Fxq {profile.compatible}
for other in {others}; do
    if printf '%s\n' "$compat" | grep -Fxq "$other"; then exit 69; fi
done
addresses=$(ip -o -4 address show dev usb0)
test "$(printf '%s\n' "$addresses" | tr -s ' ' | cut -d ' ' -f4)" = '{profile.remote}/16'
test "$(uname -m)" = aarch64
test "$(cat /proc/1/comm)" = systemd
grep -Eq '^ID="?manjaro-arm"?$' /etc/os-release
test "$(findmnt -n -o FSTYPE --mountpoint /)" = overlay
test "$(findmnt -n -o FSTYPE --mountpoint /run)" = tmpfs
test "$(findmnt -n -o FSTYPE --mountpoint /run/akita/lower)" = squashfs
findmnt -n -o OPTIONS --mountpoint /run/akita/lower | tr ',' '\n' | grep -Fxq ro
routes=$(ip -4 route show default && ip -6 route show default)
test -z "$routes"
for d in /sys/block/*; do
    case "$(basename "$d")" in ram*|loop*|zram*|'*') ;; *) exit 69 ;; esac
done
printf '{device.upper()}_MANJARO %s\n' "$(uname -r)"
"""


REPORT = report_for("akita")


def output(*args):
    return subprocess.check_output(args, text=True, timeout=6, stderr=subprocess.DEVNULL,
                                   env={**os.environ, "LC_ALL": "C"})


def auto_source(address: str) -> bool:
    """RFC 3927 section 2.1 excludes the first and last /24."""
    try:
        ip = IPv4Address(address)
    except ValueError:
        return False
    return (ip.is_link_local and 1 <= ip.packed[2] <= 254
            and all(address != p.remote for p in PROFILES.values()))


def mac_link(iface: str, config: str, route: str, routes: str, device="akita", *, source=None) -> bool:
    profile = PROFILES[device]
    if source is None:
        source = profile.local
    elif not auto_source(source):
        return False
    pairs = re.findall(r"^[ \t]*(route to|\w+):[ \t]+([^\n]+)$", route, re.M)
    fields = dict(pairs)
    flags = {flag.strip() for flag in fields.get("flags", "").strip("<> ").split(",")}
    addr = re.findall(r"^\s+inet\s+(\S+)\s+netmask\s+(\S+)", config, re.M)
    return (config.startswith(iface + ":") and re.search(r"\bUP\b", config.splitlines()[0]) is not None
            and "status: inactive" not in config
            and addr == [(source, "0xffff0000")]
            and len(pairs) == len(fields) and "gateway" not in fields
            and fields.get("route to", "").strip() in {profile.remote, f"{profile.remote}%{iface}"}
            and fields.get("interface", "").strip() == iface
            and "UP" in flags and not flags.intersection({"GATEWAY", "REJECT", "BLACKHOLE", "LOCAL"})
            and not any(row and row[0] in {"default", "0.0.0.0/0", "::/0"} and iface in row
                        for row in map(str.split, routes.splitlines())))


def linux_link(iface: str, addrs: list, routes: list, defaults: list, driver: str, device="akita") -> bool:
    profile = PROFILES[device]
    selected = [addr for addr in addrs if addr.get("ifname") == iface]
    link_local = [item.get("local") for addr in addrs for item in addr.get("addr_info", [])
                  if item.get("family") == "inet" and item.get("local", "").startswith("169.254.")]
    if (driver != "cdc_ncm" or len(selected) != 1 or len(routes) != 1 or defaults
            or link_local != [profile.local]):
        return False
    addr, route = selected[0], routes[0]
    prefixes = [(item.get("local"), item.get("prefixlen")) for item in addr.get("addr_info", [])
                if item.get("family") == "inet"]
    return (addr.get("ifname") == iface and "UP" in addr.get("flags", [])
            and prefixes == [(profile.local, 16)] and route.get("dev") == iface
            and route.get("dst") == profile.remote and route.get("from", route.get("prefsrc")) == profile.local
            and route.get("prefsrc", profile.local) == profile.local
            and route.get("type", "unicast") == "unicast" and not route.get("gateway") and not route.get("via"))


def require_link(iface: str, device="akita", *, mac_auto_link_local=False, mac_usb_ncm=False) -> str:
    """Return the checked source on the selected direct link. Never configure it."""
    if not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_.-]{0,14}", iface):
        raise ValueError("Invalid interface name")
    if mac_auto_link_local and sys.platform != "darwin":
        raise ValueError("--mac-auto-link-local requires macOS")
    if mac_usb_ncm and not mac_auto_link_local:
        raise ValueError("--mac-usb-ncm requires --mac-auto-link-local")
    profile = PROFILES[device]
    source = profile.local
    # All loaders use the same /16. Reject a second link-local address even
    # when the current route would happen to choose the requested interface.
    if sys.platform == "darwin":
        configs = output("/sbin/ifconfig" if mac_usb_ncm else "ifconfig", "-a")
        links = re.findall(r"^[ \t]+inet[ \t]+(169\.254\.\S+)", configs, re.M)
        selected = [c for c in re.split(r"(?=^\S)", configs, flags=re.M) if c.startswith(iface + ":")]
        scope = ()
        if mac_auto_link_local:
            if len(links) != 1 or not auto_source(links[0]):
                raise ValueError("Expected one non-reserved IPv4 link-local host address")
            source = links[0]
            scope = ("-ifscope", iface)
        if mac_usb_ncm:
            if __package__:
                from . import mac_ncm
            else:
                import mac_ncm
            if not re.fullmatch("en[0-9]+", iface) or len(selected) != 1:
                raise ValueError("Expected a single selected Ethernet interface")
            mac_ncm.verify(iface, device, source, profile.remote, selected[0], output)
            return source
        ok = (bool(re.fullmatch("en[0-9]+", iface)) and links == [source] and len(selected) == 1
              and mac_link(iface, selected[0], output("route", "-n", "get", *scope, profile.remote),
                           output("netstat", "-rn"), device, source=source))
    elif sys.platform.startswith("linux"):
        driver = (Path("/sys/class/net") / iface / "device/driver").resolve(strict=True).name
        ok = linux_link(
            iface, json.loads(output("ip", "-j", "address", "show")),
            json.loads(output("ip", "-j", "route", "get", profile.remote, "from", profile.local)),
            [entry for family in ("-4", "-6") for entry in json.loads(
                output("ip", "-j", family, "route", "show", "default", "dev", iface))],
            driver, device)
    else:
        raise ValueError("This host can perform offline validation only")
    if not ok:
        raise ValueError(f"Expected a single direct link from {source}/16 to {profile.remote} "
                         "without a default route or competing link-local addresses")
    return source


def ssh_args(hosts: Path, upload: bool, device="akita", *, source=None) -> list[str]:
    profile = PROFILES[device]
    if source is None:
        source = profile.local
    elif source != profile.local and (sys.platform != "darwin" or not auto_source(source)):
        raise ValueError("Invalid SSH source address")
    if any(c in str(hosts) for c in '\n\r"\\%$'):
        raise ValueError("Unsupported temporary directory name")
    return ["ssh", "-F", "/dev/null", "-T", "-b", source,
            "-p", "2222" if upload else "2223", "-i", "./client",
            "-o", "IdentitiesOnly=yes", "-o", "IdentityAgent=none", "-o", "BatchMode=yes",
            "-o", "PreferredAuthentications=publickey", "-o", "StrictHostKeyChecking=yes",
            "-o", "HostKeyAlgorithms=ssh-ed25519", "-o", "GlobalKnownHostsFile=/dev/null",
            "-o", f'UserKnownHostsFile="{hosts}"', "-o", f"HostKeyAlias={profile.alias}",
            "-o", "CheckHostIP=no", "-o", "UpdateHostKeys=no", "-o", "ConnectTimeout=5",
            "-o", "ConnectionAttempts=1", "-o", "ClearAllForwardings=yes",
            "-o", "ForwardAgent=no", "-o", "LogLevel=ERROR", "root@" + profile.remote,
            "load-root" if upload else report_for(device)]


def transfer(folder: Path, info: dict, iface: str, upload: bool, *, start_seat=False, device="akita",
             mac_auto_link_local=False, mac_usb_ncm=False):
    if mac_usb_ncm and (not mac_auto_link_local or sys.platform != "darwin"):
        raise ValueError("--mac-usb-ncm requires macOS and --mac-auto-link-local")
    if device not in PROFILES or not matches_release(device, info["release"]):
        raise ValueError("Board kernel release does not match the requested device")
    if start_seat and device != "akita":
        raise ValueError("Starting a seat is supported only on Akita")
    if upload and start_seat:
        raise ValueError("Verify the RAM boot before requesting a separate session")
    key = info["host_pub"].split()
    if len(key) < 2 or key[0] != "ssh-ed25519" or not re.fullmatch("[A-Za-z0-9+/]+=*", key[1]):
        raise ValueError("Expected a verified Ed25519 host key")
    with tempfile.TemporaryDirectory(prefix=f"{device}-ncm-") as tmp:
        hosts = Path(tmp) / "known_hosts"
        hosts.write_text(f"{PROFILES[device].alias} {key[0]} {key[1]}\n", encoding="ascii")
        kwargs = dict(cwd=folder, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        source = None

        def verified_command(load):
            nonlocal source
            if not mac_auto_link_local:
                require_link(iface, device)
                return ssh_args(hosts, load, device)
            if mac_usb_ncm:
                current = require_link(iface, device, mac_auto_link_local=True, mac_usb_ncm=True)
            else:
                current = require_link(iface, device, mac_auto_link_local=True)
            if source is not None and source != current:
                raise ValueError("USB source address changed during the operation")
            source = current
            return ssh_args(hosts, load, device, source=source)

        if upload:
            # Recheck the exact file descriptor handed to SSH, including
            # same-length replacements since the offline board check.
            with (folder / "root.sqfs").open("rb", buffering=0) as root:
                digest = hashlib.sha256()
                for block in iter(lambda: root.read(1024 * 1024), b""):
                    digest.update(block)
                if root.tell() != info["root_size"] or digest.hexdigest() != info.get("root_sha256"):
                    raise ValueError("Root changed after verification")
                root.seek(0)
                result = subprocess.run(verified_command(True), stdin=root, timeout=320, **kwargs)
            if result.returncode or result.stdout.strip() != b"AKITA_ROOT_VERIFIED":
                raise RuntimeError("No matching integrity acknowledgement. Inspect the loader before retrying.")
            print("The loader acknowledged the root in RAM. Waiting for Manjaro.")
        deadline = time.monotonic() + (90 if upload else 0)
        while True:
            report = subprocess.run(verified_command(False), input=b"", timeout=12, **kwargs)
            if report.returncode == 0:
                break
            # Retry only startup of the second server. Never repeat the upload.
            if (report.returncode != 255 or time.monotonic() >= deadline
                    or not any(x in report.stderr.lower() for x in (b"connection refused", b"timed out"))):
                raise RuntimeError("Post-boot checks failed. Verify the link, host identity and boot state.")
            time.sleep(1)
        if report.stdout.strip() != (device.upper() + "_MANJARO " + info["release"]).encode("ascii"):
            raise RuntimeError("Unexpected system or kernel release")
        print(f"Verified {device.capitalize()}, Manjaro ARM, systemd, volatile root and no visible internal block device.")
        if start_seat:
            if __package__:
                from . import seat
            else:
                import seat
            pin = seat.prompt()
            command = verified_command(False)
            command[-1] = seat.AKITA
            result = subprocess.run(command, input=pin, timeout=100, **kwargs)
            del pin
            seat.check_started(result)


class Once(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        if getattr(namespace, self.dest) is not None or not values:
            parser.error(f"Supply {option_string} once with a nonempty value")
        setattr(namespace, self.dest, values)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("board", type=Path, help="Trusted private owner/board directory")
    parser.add_argument("--device", choices=PROFILES, action=Once, help="Board profile (default akita)")
    parser.add_argument("--mac-auto-link-local", action="store_true",
                        help="Use the selected macOS interface's existing IPv4 link-local address")
    parser.add_argument("--mac-usb-ncm", action="store_true",
                        help="With --mac-auto-link-local, verify the USB gadget, NCM driver and routing table")
    operation = parser.add_mutually_exclusive_group()
    operation.add_argument("--load-root", action=Once, metavar="IFACE",
                           help="Send the pinned root to an already running USB loader")
    operation.add_argument("--report", action=Once, metavar="IFACE", help="Check a running lab without a transfer")
    operation.add_argument("--start-seat", action=Once, metavar="IFACE",
                           help="Prompt for a new temporary PIN and start Phosh on a running Akita RAM lab")
    args = parser.parse_args(argv)
    device = args.device or "akita"
    iface = args.load_root or args.report or args.start_seat
    if args.mac_usb_ncm and not args.mac_auto_link_local:
        parser.error("--mac-usb-ncm requires --mac-auto-link-local")
    if args.mac_auto_link_local and (sys.platform != "darwin" or not iface):
        parser.error("--mac-auto-link-local requires macOS and an operation with an explicit interface")
    if args.start_seat and device != "akita":
        parser.error("--start-seat is supported only on Akita")
    os.umask(0o077)
    try:
        info = verify_board(args.board, device=device)
        print(f"Verified local inputs for {info['release']} ({info['root_size']} bytes of SquashFS).")
        if iface:
            options = {"mac_usb_ncm": True} if args.mac_usb_ncm else {}
            transfer(args.board.resolve(strict=True), info, iface, bool(args.load_root),
                     start_seat=bool(args.start_seat), device=device, mac_auto_link_local=args.mac_auto_link_local,
                     **options)
    except (ValueError, OSError, RuntimeError, subprocess.SubprocessError) as exc:
        raise SystemExit(f"Stopped. {exc}") from exc


if __name__ == "__main__":
    main()
