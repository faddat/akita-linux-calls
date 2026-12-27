#!/usr/bin/env python3
"""Read-only summary of probed DRM connectors and touchscreen input devices."""

from __future__ import annotations

import argparse
from pathlib import Path


def read_text(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8", errors="replace").strip()
    except (OSError, UnicodeError):
        return None


def driver_name(path: Path) -> str | None:
    try:
        return path.resolve(strict=True).name
    except OSError:
        return None


def drm_report(root: Path) -> list[str]:
    lines: list[str] = []
    drm = root / "class/drm"
    cards = sorted(p for p in drm.glob("card[0-9]*") if p.name[4:].isdigit() and p.is_dir())
    for card in cards:
        driver = driver_name(card / "device/driver") or "unknown driver"
        lines.append(f"DRM {card.name}: {driver}")
        connectors = sorted(p for p in drm.glob(f"{card.name}-*") if p.is_dir())
        for connector in connectors:
            status = read_text(connector / "status") or "unavailable"
            modes = read_text(connector / "modes") or "none reported"
            # Keep diagnostics bounded if a kernel exposes an unexpectedly long mode list.
            mode_list = ", ".join(modes.splitlines()[:8])
            if len(mode_list) > 100:
                mode_list = mode_list[:97] + "..."
            lines.append(f"  {connector.name}: {status}; modes: {mode_list}")
    if not cards:
        lines.append("DRM: no probed card devices found")
    return lines


def touch_report(root: Path) -> list[str]:
    lines: list[str] = []
    input_root = root / "class/input"
    for event in sorted(input_root.glob("event[0-9]*")):
        name = read_text(event / "device/name")
        driver = driver_name(event / "device/driver")
        if not name:
            continue
        # Report only touch-like names; do not inspect event nodes or input data.
        if not any(token in name.casefold() for token in ("touch", "goodix", "berlin")):
            continue
        lines.append(f"Touch input {event.name}: {name} (driver: {driver or 'unknown'})")
    if not lines:
        lines.append("Touch input: no probed touch event device found")
    return lines


def report(root: Path) -> str:
    return "\n".join(drm_report(root) + touch_report(root))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("/sys"), help="sysfs root (default: /sys)")
    args = parser.parse_args()
    print(report(args.root))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
