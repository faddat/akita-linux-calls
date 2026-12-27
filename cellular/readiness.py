#!/usr/bin/env python3
"""Read-only summary of Linux cellular data and IMS voice indicators."""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import stat
import subprocess
import time
from contextlib import ExitStack
from pathlib import Path


SAFE_MODEM_FIELDS = {
    "modem.generic.state": "state",
    "modem.generic.access-technologies": "access",
    "modem.generic.signal-quality.value": "signal",
}
INDEXED_ACCESS_FIELD = re.compile(r"modem\.generic\.access-technologies\.value\[\d+\]")
SAFE_ACCESS_TECHNOLOGIES = {
    "lte", "5g", "nr5g", "gsm", "umts", "edge", "hspa", "hspa-plus",
    "evdo", "cdma1x", "td-scdma",
}
SAFE_STATES = {
    "unknown", "failed", "initializing", "locked", "disabled", "disabling",
    "enabling", "enabled", "searching", "registered", "connecting", "connected",
    "disconnecting", "scanning", "registration-denied", "suspended",
}
SITD_STATE = Path("/run/omamobile-sit/state.json")
SITD_LIMIT = 64 * 1024
SITD_MAX_AGE = 60  # Local snapshot policy. SITD publishes changes, not heartbeats.
SITD_LABEL = "SITD IMS voice indicator: "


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
        access_values: list[str] = []
        if not code:
            for line in data.splitlines():
                key, sep, value = line.partition(":")
                key = key.strip()
                field = SAFE_MODEM_FIELDS.get(key)
                if field is None and INDEXED_ACCESS_FIELD.fullmatch(key):
                    field = "access"
                if sep and field is not None:
                    value = value.strip().lower()
                    if field == "state":
                        value = value if value in SAFE_STATES else "unknown"
                    elif field == "access":
                        # mmcli 1.24 key-value output represents this D-Bus
                        # array as access-technologies.length and value[n].
                        access_values.extend(
                            x for x in re.findall(r"[a-z0-9_-]+", value)
                            if x in SAFE_ACCESS_TECHNOLOGIES
                        )
                    elif field == "signal":
                        value = value if value.isdecimal() and int(value) <= 100 else "unknown"
                    if field != "access":
                        found[field] = value
        if access_values:
            found["access"] = ",".join(dict.fromkeys(access_values))
        summary = ", ".join(f"{key}={found[key]}" for key in ("state", "access", "signal") if key in found)
        lines.append(f"  modem {path.rsplit('/', 1)[-1]}: {summary or 'state unavailable'}")
    return lines


def _unique_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("duplicate field")
    return fields


def _invalid_number(_value):
    raise ValueError("nonstandard JSON number")


def _sitd_snapshot(path: Path, owner: int) -> dict:
    """Read only the public snapshot. The control group can traverse, but
    cannot list, the runtime directory, so Linux needs O_PATH here."""
    if not path.is_absolute() or ".." in path.parts or path.name != "state.json":
        raise ValueError("unexpected snapshot path")
    with ExitStack() as stack:
        parent = None
        for name in path.parent.parts:
            parent = os.open(name, getattr(os, "O_PATH", os.O_RDONLY) | os.O_DIRECTORY | os.O_NOFOLLOW,
                             dir_fd=parent)
            stack.callback(os.close, parent)
        directory = os.fstat(parent)
        if directory.st_uid != owner or directory.st_mode & 0o022:
            raise ValueError("unsafe runtime directory")
        entry = os.stat(path.name, dir_fd=parent, follow_symlinks=False)
        if (not stat.S_ISREG(entry.st_mode) or stat.S_IMODE(entry.st_mode) != 0o644
                or entry.st_uid != owner or entry.st_nlink != 1 or not 0 < entry.st_size <= SITD_LIMIT):
            raise ValueError("unsafe public snapshot")
        fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        stack.callback(os.close, fd)
        if not os.path.samestat(entry, os.fstat(fd)):
            raise ValueError("snapshot replaced")
        raw = os.read(fd, SITD_LIMIT + 1)
        current = os.stat(path.name, dir_fd=parent, follow_symlinks=False)
        if (len(raw) != entry.st_size or not os.path.samestat(entry, current)
                or current.st_ctime_ns != entry.st_ctime_ns):
            raise ValueError("snapshot changed")
    state = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_fields, parse_constant=_invalid_number)
    if not isinstance(state, dict) or set(state) != {"modem", "calls", "sms", "updated"}:
        raise ValueError("unexpected public status")
    if (not isinstance(state["sms"], dict) or set(state["sms"]) != {"unread"}
            or not isinstance(state["calls"], list)
            or any(not isinstance(call, dict) or set(call) != {"direction", "state"} for call in state["calls"])):
        raise ValueError("unexpected public status")
    now = int(time.time())
    updated = state["updated"]
    if (type(updated) is not int or not 0 <= now - updated <= SITD_MAX_AGE
            or not 0 <= now - int(entry.st_mtime) <= SITD_MAX_AGE):
        raise ValueError("snapshot outside freshness window")
    return state["modem"]


def sitd_voice_summary(path: Path = SITD_STATE, *, owner: int = 0) -> str:
    """Report only SITD's recent IMS voice flag, never infer it from data or SMS."""
    unavailable = SITD_LABEL + "unavailable"
    try:
        modem = _sitd_snapshot(path, owner)
    except (OSError, ValueError, RecursionError):
        return unavailable
    if not isinstance(modem, dict) or modem.get("present") is not True or modem.get("stage") != "running":
        return unavailable
    voice = modem.get("voice")
    if type(voice) is not bool or modem.get("ready") is not voice:
        return unavailable
    if modem.get("ims") not in ("registered", "failed", "off", "pending", "unknown"):
        return unavailable
    if not voice:
        return SITD_LABEL + "no"
    sim = modem.get("sim")
    if (modem["ims"] != "registered" or modem.get("radio") != "on"
            or modem.get("state") != "registered" or modem.get("registration") not in ("home", "roaming")
            or not isinstance(sim, dict) or sim.get("state") != "ready"):
        return unavailable
    return SITD_LABEL + "yes"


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
    # Never mix the host's runtime state into synthetic procfs/sysfs probes.
    if args.sys_root == Path("/sys") and args.proc_root == Path("/proc"):
        print(sitd_voice_summary())
    print("Probe is read-only; interface visibility does not prove usable IP data.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
