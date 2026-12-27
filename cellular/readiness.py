#!/usr/bin/env python3
"""Read-only summary of Linux cellular data readiness indicators."""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
from pathlib import Path


SAFE_MODEM_FIELDS = {
    "modem.generic.state": "state",
    "modem.generic.access-technologies": "access",
    "modem.generic.signal-quality.value": "signal",
}
SAFE_STATES = {
    "unknown", "failed", "initializing", "locked", "disabled", "disabling",
    "enabling", "enabled", "searching", "registered", "connecting", "connected",
    "disconnecting", "scanning", "registration-denied", "suspended",
}


def read_text(path: Path, fallback: str = "unavailable") -> str:
    try:
        return path.read_text(encoding="ascii").strip()
    except (OSError, UnicodeError):
        return fallback


def run_tool(argv: list[str], timeout: float = 4.0) -> tuple[int, str]:
    """Capture tool output privately; callers must parse and allowlist it."""
    try:
        result = subprocess.run(
            argv, capture_output=True, text=True, timeout=timeout, check=False,
            env={**os.environ, "LC_ALL": "C"},
        )
    except (OSError, subprocess.TimeoutExpired):
        return 127, ""
    return result.returncode, result.stdout


def pci_summary(sys_root: Path) -> list[str]:
    devices = sys_root / "bus/pci/devices"
    try:
        entries = sorted(devices.iterdir())
    except OSError:
        return ["PCI: sysfs unavailable"]
    if not entries:
        return ["PCI: no enumerated functions"]
    lines = [f"PCI: {len(entries)} function(s) enumerated"]
    # Do not infer that a vendor/device ID is the modem. A future kernel may
    # expose the link but not the CPIF driver or a usable modem client.
    for entry in entries:
        driver = "unbound"
        try:
            driver = (entry / "driver").resolve(strict=True).name
        except OSError:
            pass
        lines.append(f"  {entry.name}: driver={driver}")
    return lines


def rmnet_summary(sys_root: Path) -> tuple[list[str], set[str]]:
    net = sys_root / "class/net"
    try:
        names = sorted(p.name for p in net.iterdir() if re.fullmatch(r"rmnet[0-9]+", p.name))
    except OSError:
        return ["rmnet: sysfs unavailable"], set()
    if not names:
        return ["rmnet: no rmnet interfaces"], set()
    lines = [f"rmnet: {len(names)} interface(s)"]
    for name in names:
        base = net / name
        state = read_text(base / "operstate")
        carrier = read_text(base / "carrier")
        lines.append(f"  {name}: operstate={state}, carrier={carrier}")
    return lines, set(names)


def default_rmnet_routes(proc_root: Path, rmnet_names: set[str]) -> list[str]:
    """Report only presence of IPv4 default route on a visible rmnet link."""
    route = proc_root / "net/route"
    try:
        rows = route.read_text(encoding="ascii").splitlines()[1:]
    except (OSError, UnicodeError):
        return ["IPv4 route: /proc/net/route unavailable"]
    matches = []
    for row in rows:
        fields = row.split()
        if len(fields) >= 8 and fields[0] in rmnet_names and fields[1] == "00000000":
            try:
                flags = int(fields[3], 16)
            except ValueError:
                continue
            if flags & 1:
                matches.append(fields[0])
    if matches:
        return ["IPv4 default route: present on " + ", ".join(matches)]
    return ["IPv4 default route: none on rmnet"]


def nm_summary() -> list[str]:
    tool = shutil.which("nmcli")
    if not tool:
        return ["NetworkManager: nmcli not installed"]
    code, output = run_tool([tool, "--terse", "--escape", "no", "--fields", "DEVICE,TYPE,STATE", "device", "status"])
    if code:
        return ["NetworkManager: query unavailable"]
    rows = []
    for line in output.splitlines():
        fields = line.split(":", 2)
        if len(fields) == 3:
            name, kind, state = fields
            safe_state = state if re.fullmatch(r"[A-Za-z -]+", state) else "unknown"
            if re.fullmatch(r"rmnet[0-9]+", name) or kind in {"gsm", "wwan"}:
                rows.append(f"  {name}: type={kind}, state={safe_state}")
    return ["NetworkManager: no cellular device reported"] if not rows else ["NetworkManager cellular devices:", *rows]


def modemmanager_summary() -> list[str]:
    tool = shutil.which("mmcli")
    if not tool:
        return ["ModemManager: mmcli not installed"]
    code, output = run_tool([tool, "--list-modems"])
    if code:
        return ["ModemManager: service/query unavailable"]
    paths = re.findall(r"/org/freedesktop/ModemManager1/Modem/[0-9]+", output)
    if not paths:
        return ["ModemManager: no modem object reported"]
    lines = [f"ModemManager: {len(paths)} modem object(s)"]
    for path in paths:
        code, data = run_tool([tool, f"--modem={path}", "--output-keyvalue"])
        found: dict[str, str] = {}
        if not code:
            for line in data.splitlines():
                key, sep, value = line.partition(":")
                if sep and key.strip() in SAFE_MODEM_FIELDS:
                    field = SAFE_MODEM_FIELDS[key.strip()]
                    value = value.strip().lower()
                    if field == "state":
                        value = value if value in SAFE_STATES else "unknown"
                    elif field == "access":
                        # mmcli returns a comma-separated enum list.
                        value = ",".join(x for x in re.findall(r"[a-z0-9_-]+", value) if x in {"lte", "5g", "nr5g", "gsm", "umts", "edge", "hspa", "hspa-plus", "evdo", "cdma1x", "td-scdma"}) or "unknown"
                    elif field == "signal":
                        value = value if value.isdecimal() and int(value) <= 100 else "unknown"
                    found[field] = value
        summary = ", ".join(f"{key}={found[key]}" for key in ("state", "access", "signal") if key in found)
        lines.append(f"  modem {path.rsplit('/', 1)[-1]}: {summary or 'state unavailable'}")
    return lines


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sys-root", type=Path, default=Path("/sys"), help="sysfs root (fixtures only)")
    parser.add_argument("--proc-root", type=Path, default=Path("/proc"), help="procfs root (fixtures only)")
    args = parser.parse_args()
    lines, names = rmnet_summary(args.sys_root)
    print("\n".join(pci_summary(args.sys_root)))
    print("\n".join(lines))
    print("\n".join(default_rmnet_routes(args.proc_root, names)))
    print("\n".join(nm_summary()))
    print("\n".join(modemmanager_summary()))
    print("Probe is read-only; interface visibility does not prove usable IP data.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
