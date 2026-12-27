#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Check private Akita inputs. Optional USB operations require a running lab kernel."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

LOCAL = "169.254.42.2"
REMOTE = "169.254.42.1"
ALIAS = "akita-private-board"

# Both SSH servers use the same pinned host identity. Upload and report modes
# perform only the read-only checks below after boot. Starting Phosh is opt-in.
REPORT = r"""
set -eu
test "$(cat /run/akita/transport)" = 'akita usb0 169.254.42.1'
tr '\000' '\n' </proc/device-tree/compatible | grep -Fxq google,zuma-akita
test "$(uname -m)" = aarch64
test "$(cat /proc/1/comm)" = systemd
grep -Eq '^ID="?manjaro-arm"?$' /etc/os-release
test "$(findmnt -n -o FSTYPE --mountpoint /)" = overlay
test "$(findmnt -n -o FSTYPE --mountpoint /run)" = tmpfs
test "$(findmnt -n -o FSTYPE --mountpoint /run/akita/lower)" = squashfs
findmnt -n -o OPTIONS --mountpoint /run/akita/lower | tr ',' '\n' | grep -Fxq ro
test -z "$(ip -4 route show default)"
test -z "$(ip -6 route show default)"
for d in /sys/block/*; do
    case "$(basename "$d")" in ram*|loop*|zram*|'*') ;; *) exit 69 ;; esac
done
printf 'AKITA_MANJARO %s\n' "$(uname -r)"
"""


def output(*args):
    return subprocess.check_output(args, text=True, timeout=6, stderr=subprocess.DEVNULL,
                                   env={**os.environ, "LC_ALL": "C"})


def mac_link(iface: str, config: str, route: str, routes: str) -> bool:
    fields = dict(re.findall(r"^[ \t]*(\w+):[ \t]+([^\n]+)$", route, re.M))
    flags = set(fields.get("flags", "").strip("<> ").split(","))
    addr = re.findall(r"^\s+inet\s+(\S+)\s+netmask\s+(\S+)", config, re.M)
    return (config.startswith(iface + ":") and "UP" in config.splitlines()[0]
            and addr == [(LOCAL, "0xffff0000")]
            and fields.get("interface", "").strip() == iface
            and "UP" in flags and not flags.intersection({"GATEWAY", "REJECT", "BLACKHOLE"})
            and not any(line.split()[:1] == ["default"] and iface in line.split()
                        for line in routes.splitlines()))


def linux_link(iface: str, addrs: list, routes: list, defaults: list, driver: str) -> bool:
    if driver != "cdc_ncm" or len(addrs) != 1 or len(routes) != 1 or defaults:
        return False
    addr, route = addrs[0], routes[0]
    prefixes = [(item.get("local"), item.get("prefixlen")) for item in addr.get("addr_info", [])
                if item.get("family") == "inet"]
    return (addr.get("ifname") == iface and "UP" in addr.get("flags", [])
            and prefixes == [(LOCAL, 16)] and route.get("dev") == iface
            and route.get("dst") == REMOTE and route.get("from", route.get("prefsrc")) == LOCAL
            and not route.get("gateway") and not route.get("via"))


def require_link(iface: str):
    """Require a direct interface without a gateway. Never configure it here."""
    if not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_.-]{0,14}", iface):
        raise ValueError("Invalid interface name")
    if sys.platform == "darwin":
        ok = bool(re.fullmatch("en[0-9]+", iface)) and mac_link(
            iface, output("ifconfig", iface), output("route", "-n", "get", REMOTE), output("netstat", "-rn"))
    elif sys.platform.startswith("linux"):
        driver = (Path("/sys/class/net") / iface / "device/driver").resolve(strict=True).name
        ok = linux_link(
            iface, json.loads(output("ip", "-j", "address", "show", "dev", iface)),
            json.loads(output("ip", "-j", "route", "get", REMOTE, "from", LOCAL)),
            [entry for family in ("-4", "-6") for entry in json.loads(
                output("ip", "-j", family, "route", "show", "default", "dev", iface))],
            driver)
    else:
        raise ValueError("This host can perform offline validation only")
    if not ok:
        raise ValueError(f"Expected a direct link from {LOCAL}/16 to {REMOTE} without a default route")


def ssh_args(hosts: Path, upload: bool) -> list[str]:
    if any(c in str(hosts) for c in '\n\r"\\%$'):
        raise ValueError("Unsupported temporary directory name")
    return ["ssh", "-F", "/dev/null", "-T", "-b", LOCAL,
            "-p", "2222" if upload else "2223", "-i", "./client",
            "-o", "IdentitiesOnly=yes", "-o", "IdentityAgent=none", "-o", "BatchMode=yes",
            "-o", "PreferredAuthentications=publickey", "-o", "StrictHostKeyChecking=yes",
            "-o", "HostKeyAlgorithms=ssh-ed25519", "-o", "GlobalKnownHostsFile=/dev/null",
            "-o", f'UserKnownHostsFile="{hosts}"', "-o", f"HostKeyAlias={ALIAS}",
            "-o", "CheckHostIP=no", "-o", "UpdateHostKeys=no", "-o", "ConnectTimeout=5",
            "-o", "ConnectionAttempts=1", "-o", "ClearAllForwardings=yes",
            "-o", "ForwardAgent=no", "-o", "LogLevel=ERROR", "root@" + REMOTE,
            "load-root" if upload else REPORT]


def transfer(folder: Path, info: dict, iface: str, upload: bool, *, start_seat=False):
    if upload and start_seat:
        raise ValueError("Verify the RAM boot before requesting a separate session")
    key = info["host_pub"].split()
    if len(key) < 2 or key[0] != "ssh-ed25519" or not re.fullmatch("[A-Za-z0-9+/]+=*", key[1]):
        raise ValueError("Expected a verified Ed25519 host key")
    with tempfile.TemporaryDirectory(prefix="akita-ncm-") as tmp:
        hosts = Path(tmp) / "known_hosts"
        hosts.write_text(f"{ALIAS} {key[0]} {key[1]}\n", encoding="ascii")
        kwargs = dict(cwd=folder, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if upload:
            require_link(iface)
            with (folder / "root.sqfs").open("rb") as root:
                if os.fstat(root.fileno()).st_size != info["root_size"]:
                    raise ValueError("Root changed after verification")
                result = subprocess.run(ssh_args(hosts, True), stdin=root, timeout=320, **kwargs)
            if result.returncode or result.stdout.strip() != b"AKITA_ROOT_VERIFIED":
                raise RuntimeError("No matching integrity acknowledgement. Inspect the loader before retrying.")
            print("The loader acknowledged the root in RAM. Waiting for Manjaro.")
        deadline = time.monotonic() + (90 if upload else 0)
        while True:
            require_link(iface)
            report = subprocess.run(ssh_args(hosts, False), input=b"", timeout=12, **kwargs)
            if report.returncode == 0:
                break
            # Retry only startup of the second server. Never repeat the upload.
            if (report.returncode != 255 or time.monotonic() >= deadline
                    or not any(x in report.stderr.lower() for x in (b"connection refused", b"timed out"))):
                raise RuntimeError("Post-boot checks failed. Verify the link, host identity and boot state.")
            time.sleep(1)
        if report.stdout.strip() != ("AKITA_MANJARO " + info["release"]).encode("ascii"):
            raise RuntimeError("Unexpected system or kernel release")
        print("Verified Akita, Manjaro ARM, systemd, volatile root and no visible internal block device.")
        if start_seat:
            import seat
            pin = seat.prompt()
            require_link(iface)
            command = ssh_args(hosts, False)
            command[-1] = seat.AKITA
            result = subprocess.run(command, input=pin, timeout=100, **kwargs)
            del pin
            seat.check_started(result)


def main():
    from board_check import verify_board
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("board", type=Path, help="Trusted private owner/board directory")
    operation = parser.add_mutually_exclusive_group()
    operation.add_argument("--load-root", metavar="IFACE", help="Send the pinned root to an already running USB loader")
    operation.add_argument("--report", metavar="IFACE", help="Check a running lab without a transfer")
    operation.add_argument("--start-seat", metavar="IFACE",
                           help="Prompt for a new temporary PIN and start Phosh on a running Akita RAM lab")
    args = parser.parse_args()
    os.umask(0o077)
    try:
        info = verify_board(args.board)
        print(f"Verified local inputs for {info['release']} ({info['root_size']} bytes of SquashFS).")
        iface = args.load_root or args.report or args.start_seat
        if iface:
            transfer(args.board.resolve(strict=True), info, iface, bool(args.load_root),
                     start_seat=bool(args.start_seat))
    except (ValueError, OSError, RuntimeError, subprocess.SubprocessError) as exc:
        raise SystemExit(f"Stopped. {exc}") from exc


if __name__ == "__main__":
    main()
