# SPDX-License-Identifier: GPL-2.0-only
"""Summarize a copied Akita Linux sysfs tree. No live-device default."""

import argparse
import json
from pathlib import Path
import re
import stat

ZONES = ("big-thermal", "mid-thermal", "little-thermal", "gpu-thermal")
STATUSES = ("Charging", "Discharging", "Not charging", "Full", "Unknown")


def directory(path):
    try:
        return stat.S_ISDIR(path.lstat().st_mode)
    except OSError:
        return False


def entries(path):
    try:
        return sorted(path.iterdir()) if directory(path) else []
    except OSError:
        return []


def value(path):
    try:
        if stat.S_ISREG(path.lstat().st_mode):
            with path.open("rb") as stream:
                raw = stream.read(65)
            if len(raw) <= 64:
                return raw.removesuffix(b"\n").decode("ascii")
    except (OSError, UnicodeError):
        pass
    return None


def integer(path):
    raw = value(path)
    if raw and re.fullmatch(r"-?[0-9]{1,10}", raw):
        return int(raw)
    return None


def zone_data(zone):
    mode = value(zone / "mode")
    trips = {}
    bindings = set()
    for attr in entries(zone):
        match = re.fullmatch(r"trip_point_([0-9]{1,4})_type", attr.name)
        if match:
            index = match[1]
            if integer(zone / f"trip_point_{index}_temp") is not None:
                trips[int(index)] = value(attr)
        elif re.fullmatch(r"cdev[0-9]+_trip_point", attr.name):
            bindings.add(integer(attr))
    return {
        "temp_millicelsius": integer(zone / "temp"),
        "mode": mode if mode in ("enabled", "disabled") else None,
        "critical_trip_observed": "critical" in trips.values(),
        "passive_binding_observed": any(
            kind == "passive" and index in bindings for index, kind in trips.items()
        ),
    }


def battery_data(supply):
    if not directory(supply) or value(supply / "type") != "Battery":
        return None
    status = value(supply / "status")
    capacity = integer(supply / "capacity")
    temp = integer(supply / "temp")
    return {
        "status": status if status in STATUSES else None,
        "capacity_percent": capacity if capacity in range(101) else None,
        "temp_decicelsius": temp,
        "matches_reported_akita_default": None if temp is None else temp == 220,
        "voltage_microvolts": integer(supply / "voltage_now"),
        "current_microamps": integer(supply / "current_now"),
    }


def inspect(root):
    """Use only trusted, static copies with ordinary directories and files."""
    root = root.resolve(strict=True)
    if (
        root == Path("/")
        or root.parts[1] in {"sys", "dev", "proc"}
        or not directory(root / "class")
    ):
        raise ValueError("expected an offline sysfs copy")
    classes = root / "class"
    zones = {name: [] for name in ZONES}
    for zone in entries(classes / "thermal"):
        if re.fullmatch(r"thermal_zone[0-9]+", zone.name) and directory(zone):
            name = value(zone / "type")
            if name in zones:
                zones[name].append(zone_data(zone))
    power = classes / "power_supply"
    return {
        "thermal": zones,
        "battery": battery_data(power / "max170xx_battery")
        if directory(power)
        else None,
        "protection_verified": False,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    try:
        report = inspect(parser.parse_args().snapshot)
    except (OSError, RuntimeError, ValueError):
        parser.error("expected an offline sysfs copy containing class/")
    print(json.dumps(report, indent=2))
