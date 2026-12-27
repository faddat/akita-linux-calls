#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Inspect one saved Akita MP1.0 Fastboot JSON observation offline."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import stat
import sys


MAX_BYTES = 16 * 1024
PROFILE = {
    "product": "akita",
    "hw-revision": "MP1.0",
    "is-userspace": "no",
    "unlocked": "yes",
    "secure": "yes",
    "version-bootloader": "akita-17.0-16433839",
    "slot-count": "2",
    "snapshot-update-status": "none",
    "battery-soc-ok": "yes",
}
# Exact B-side capacities for this profile, in bytes. No image is opened.
SIZES = {
    "partition-size:boot_b": 64 << 20,
    "partition-size:init_boot_b": 8 << 20,
    "partition-size:vendor_boot_b": 64 << 20,
    "partition-size:vendor_kernel_boot_b": 64 << 20,
    "partition-size:dtbo_b": 16 << 20,
}
FIELDS = {
    *PROFILE, *SIZES, "battery-voltage", "current-slot",
    *(f"slot-{field}:{slot}" for slot in "ab" for field in ("successful", "unbootable", "retry-count")),
}
LIMITS = "Observation only. Fallback, partition contents and install readiness remain unverified."


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON field")
        result[key] = value
    return result


def load_record(path: Path) -> dict[str, str]:
    # Reject special files before opening. Never include input paths, unexpected
    # keys or raw Fastboot values in diagnostics.
    if not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError("expected a regular file")
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError("expected a regular file")
        data = stream.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("oversized record")
    record = json.loads(data.decode("utf-8"), object_pairs_hook=unique_object)
    if not isinstance(record, dict) or record.keys() != FIELDS:
        raise ValueError("unexpected or missing fields")
    if not all(isinstance(value, str) for value in record.values()):
        raise ValueError("expected string values")
    return record


def validate(record: dict[str, str]) -> tuple[list[str], list[str]]:
    """Return fixed or allowlisted findings and blockers for a parsed record."""
    findings, blockers = [], []
    for field, expected in PROFILE.items():
        if record[field] != expected:
            blockers.append(f"{field} does not match the expected {expected}")
    current = record["current-slot"]
    if current == "b":
        blockers.append("Fastboot reports slot B as current. This conflicts with the proposed Linux B target.")
    elif current == "a":
        findings.append("Fastboot reports slot A as current. An Android boot from A remains unconfirmed.")
    else:
        blockers.append("current-slot is unavailable or invalid")
    if not re.fullmatch(r"[1-9][0-9]{0,6}(?: mV)?", record["battery-voltage"]):
        blockers.append("battery-voltage is unavailable or invalid")
    for field, size in SIZES.items():
        value = record[field]
        if not re.fullmatch(r"0[xX][0-9A-Fa-f]{1,16}", value) or int(value, 16) != size:
            blockers.append(f"{field} differs from the expected {size} bytes or is unavailable")

    for slot in "ab":
        label = f"Slot {slot.upper()}"
        success = record[f"slot-successful:{slot}"]
        unbootable = record[f"slot-unbootable:{slot}"]
        retry = record[f"slot-retry-count:{slot}"]
        if not re.fullmatch(r"[0-9]", retry):
            blockers.append(f"{label} retry count is unavailable or invalid")
        if any(flag not in ("yes", "no") for flag in (success, unbootable)):
            blockers.append(f"{label} boot flags are unavailable or invalid")
        elif unbootable == "yes":
            detail = " The successful=yes flag cannot override unbootable=yes." if success == "yes" else ""
            blockers.append(f"{label} is marked unbootable.{detail}")
        elif success == "no":
            detail = " No retries remain." if retry == "0" else ""
            blockers.append(f"{label} lacks a successful boot marker.{detail}")
        else:
            findings.append(f"{label} is marked bootable and successful.")
    return findings, blockers


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("record", type=Path, metavar="STATUS.json", help="Saved Check-Pixel.command JSON")
    args = parser.parse_args(argv)
    try:
        record = load_record(args.record)
    except (OSError, ValueError, RecursionError):
        print("BLOCKED. Expected one readable Check-Pixel JSON file with exactly 22 unique string fields.",
              file=sys.stderr)
        return 2
    findings, blockers = validate(record)
    for finding in findings:
        print(finding)
    for blocker in blockers:
        print("BLOCKED.", blocker)
    if not blockers:
        print("Recorded metadata matches the Akita MP1.0 profile with slot A current.")
    print(LIMITS)
    return 1 if blockers else 0


if __name__ == "__main__":
    raise SystemExit(main())
