#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Read-only ALSA topology presence check; never opens PCM/control devices."""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path


# ALSA derives a 15-character alphanumeric ID from the short name. UCM
# instead looks up the full DT model via CardLongName (see audio/capture).
TARGET_CARD_ID = "googleakitaaocc"
CARD_RE = re.compile(r"^card([0-9]+)$")
PCM_RE = re.compile(r"^pcmC([0-9]+)D([0-9]+)([cp])$")
CONTROL_RE = re.compile(r"^controlC([0-9]+)$")


def _entries(directory: Path):
    try:
        return tuple(directory.iterdir())
    except (FileNotFoundError, NotADirectoryError, PermissionError):
        return ()


def inspect_tree(sys_root: Path, dev_root: Path, card_id: str = TARGET_CARD_ID) -> dict:
    """Count the target card's sysfs endpoints by presence only.

    Reads only `/sys/class/sound/cardN/id` for an exact, caller-selected
    target-card match. It never reads ALSA control values or PCM data and never
    reports card numbers, IDs, device strings, or other identifying metadata.
    """
    sound = sys_root / "class" / "sound"
    matching_cards: set[str] = set()
    for entry in _entries(sound):
        match = CARD_RE.fullmatch(entry.name)
        if not match:
            continue
        try:
            value = (entry / "id").read_text(encoding="ascii").strip()
        except (FileNotFoundError, NotADirectoryError, PermissionError, OSError,
                UnicodeError):
            continue
        if value == card_id:
            matching_cards.add(match.group(1))

    capture = playback = 0
    expected_capture_cards: set[str] = set()
    for entry in _entries(sound):
        match = PCM_RE.fullmatch(entry.name)
        if not match or match.group(1) not in matching_cards:
            continue
        if match.group(3) == "c":
            capture += 1
            if match.group(2) == "8":
                expected_capture_cards.add(match.group(1))
        else:
            playback += 1

    control_cards = {
        match.group(1) for entry in _entries(dev_root / "snd")
        if (match := CONTROL_RE.fullmatch(entry.name))
        and match.group(1) in matching_cards
        and entry.exists()
    }
    controls = len(control_cards)
    card_present = bool(matching_cards)
    return {
        "target_card_present": card_present,
        "capture_pcm_count": capture,
        "playback_pcm_count": playback,
        "control_device_count": controls,
        "capture_endpoint_present": card_present and capture > 0 and controls > 0,
        "expected_capture_pcm8_present": bool(expected_capture_cards & control_cards),
        "playback_endpoint_present": card_present and playback > 0 and controls > 0,
        "speaker_safety_gate": "not_checked_by_this_read_only_inventory",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sys-root", type=Path, default=Path("/sys"))
    parser.add_argument("--dev-root", type=Path, default=Path("/dev"))
    parser.add_argument("--card-id", default=TARGET_CARD_ID,
                        help="exact ALSA card id to match; never printed")
    parser.add_argument("--json", action="store_true", help="emit JSON")
    args = parser.parse_args()
    result = inspect_tree(args.sys_root, args.dev_root, args.card_id)
    if args.json:
        print(json.dumps(result, sort_keys=True))
    else:
        print(f"Akita ALSA card present: {'yes' if result['target_card_present'] else 'no'}")
        print(f"Capture endpoint present: {'yes' if result['capture_endpoint_present'] else 'no'}")
        print(f"Expected capture PCM 8 present: {'yes' if result['expected_capture_pcm8_present'] else 'no'}")
        print(f"Playback endpoint present: {'yes' if result['playback_endpoint_present'] else 'no'}")
        print("Speaker safety gate: not checked by this read-only inventory")
        print("No PCM stream or ALSA control value was opened or read.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
