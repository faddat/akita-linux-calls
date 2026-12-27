#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Privacy-preserving, read-only Android booted-slot preflight for akita MP1.0."""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Callable


EXPECTED = {
    "ro.product.device": "akita",
    "ro.boot.hardware.revision": "MP1.0",
    "ro.build.id": "CP4A.261205.008.B2",
    "ro.boot.bootloader": "akita-17.0-16433839",
    "ro.boot.dtbo_idx": "18",
    "ro.boot.verifiedbootstate": "orange",
    "ro.boot.flash.locked": "0",
    "ro.build.version.security_patch": "2026-12-05",
}
SLOT_PROPERTY = "ro.boot.slot_suffix"
PROPERTIES = (*EXPECTED.keys(), SLOT_PROPERTY)
RECORD_FORMAT = "akita-android-preflight-v1"
SAFE_VALUE = re.compile(r"[A-Za-z0-9._-]{1,80}\Z")


class PreflightError(ValueError):
    pass


def parse_observation(data: object) -> dict[str, str]:
    if not isinstance(data, dict) or data.get("format") != RECORD_FORMAT:
        raise PreflightError("record format is not an akita preflight observation")
    values = data.get("properties")
    if not isinstance(values, dict) or set(values) != set(PROPERTIES):
        raise PreflightError("record properties do not match the fixed allowlist")
    clean: dict[str, str] = {}
    for key in PROPERTIES:
        value = values.get(key)
        if not isinstance(value, str) or not SAFE_VALUE.fullmatch(value):
            raise PreflightError(f"{key}: missing or unsafe value")
        clean[key] = value
    return clean


def validate(values: dict[str, str]) -> tuple[list[str], list[str]]:
    """Return errors and safe human-readable findings."""
    errors = [f"unsupported or drifted value: {key}" for key, expected in EXPECTED.items()
              if values.get(key) != expected]
    slot = values.get(SLOT_PROPERTY, "")
    if slot not in {"_a", "_b"}:
        errors.append("unsupported or missing booted slot")
    findings = [f"Android reports booted slot {slot}" if slot in {"_a", "_b"}
                else "Android booted slot is unavailable"]
    return errors, findings


def read_live(adb: str, run: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run) -> dict[str, str]:
    """Read only fixed Android properties, one getprop per single USB device."""
    values: dict[str, str] = {}
    for key in PROPERTIES:
        # Do not add adb devices, shell scripts, getprop with no key, or serials.
        argv = [adb, "-d", "shell", "getprop", key]
        try:
            result = run(argv, capture_output=True, text=True, timeout=8, check=False)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise PreflightError(f"read failed for allowlisted property {key}") from exc
        if result.returncode != 0:
            raise PreflightError(f"read failed for allowlisted property {key}")
        value = result.stdout.strip()
        if not SAFE_VALUE.fullmatch(value):
            raise PreflightError(f"empty or unsafe response for allowlisted property {key}")
        values[key] = value
    return values


def compare(records: list[dict[str, str]]) -> tuple[list[str], list[str]]:
    if len(records) != 2:
        raise PreflightError("pair comparison requires exactly two observations")
    first, second = records
    errors: list[str] = []
    for index, values in enumerate((first, second), start=1):
        item_errors, _ = validate(values)
        errors.extend(f"observation {index}: {error}" for error in item_errors)
    slots = [first.get(SLOT_PROPERTY), second.get(SLOT_PROPERTY)]
    if set(slots) != {"_a", "_b"}:
        errors.append("pair must contain one Android observation from each slot")
    for key in PROPERTIES:
        if key == SLOT_PROPERTY:
            continue
        if first.get(key) != second.get(key):
            errors.append(f"observations disagree on {key}")
    if errors:
        return errors, []
    return [], [
        "Both records show Android booted once from each slot with matching allowlisted values.",
        "This comparison does not prove fallback behavior, AVB safety, or install readiness.",
    ]


def load_record(path: Path) -> dict[str, str]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise PreflightError("could not read a valid observation record") from exc
    return parse_observation(data)


def emit_record(values: dict[str, str]) -> None:
    print(json.dumps({"format": RECORD_FORMAT, "properties": values}, indent=2, sort_keys=True))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--fixture", type=Path, help="validate one synthetic or saved JSON observation")
    mode.add_argument("--live-read-only", action="store_true", help="explicitly opt in to allowlisted adb getprop reads")
    mode.add_argument("--compare", nargs=2, metavar=("OBSERVATION_1.json", "OBSERVATION_2.json"), help="compare two JSON observations")
    parser.add_argument("--confirm-android-properties-only", action="store_true",
                        help="required with --live-read-only; confirms these fixed adb reads")
    parser.add_argument("--emit-json", action="store_true", help="print only allowlisted values as JSON")
    args = parser.parse_args(argv)

    if args.confirm_android_properties_only and not args.live_read_only:
        parser.error("--confirm-android-properties-only is only valid with --live-read-only")
    if args.live_read_only and not args.confirm_android_properties_only:
        parser.error("live reads require --confirm-android-properties-only")
    if args.compare:
        if args.emit_json:
            parser.error("--emit-json cannot be combined with --compare")
        try:
            records = [load_record(Path(p)) for p in args.compare]
            errors, findings = compare(records)
        except PreflightError as exc:
            print(f"BLOCKED: {exc}", file=sys.stderr)
            return 2
        if errors:
            for error in errors:
                print(f"BLOCKED: {error}")
            print("No fallback, AVB, or install-readiness conclusion is available.")
            return 1
        for finding in findings:
            print(finding)
        return 0

    if args.fixture:
        try:
            values = load_record(args.fixture)
        except PreflightError as exc:
            print(f"BLOCKED: {exc}", file=sys.stderr)
            return 2
    else:
        adb = shutil.which("adb")
        if not adb:
            print("BLOCKED: adb is unavailable", file=sys.stderr)
            return 2
        try:
            values = read_live(adb)
        except PreflightError as exc:
            print(f"BLOCKED: {exc}", file=sys.stderr)
            return 2

    errors, findings = validate(values)
    if args.emit_json:
        emit_record(values)
    else:
        for finding in findings:
            print(finding)
        if errors:
            for error in errors:
                print(f"BLOCKED: {error}")
            return 1
        print("Observed properties match the akita MP1.0 CP4A.261205.008.B2 profile.")
        print("This is an Android observation only; it does not prove fallback, AVB safety, or install readiness.")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
