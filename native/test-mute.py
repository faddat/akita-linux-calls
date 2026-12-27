#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Measure both directions before, during and after mute on a virtual call."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import math
import os
from pathlib import Path
import struct
import tempfile
import time

from echo import call
from lab import NAMES, require_private, ssh_config
from lab_call import audio_probe, control, expect, remote, snapshot

RATE = 8000
FREQ = {"one": 470, "two": 830}
RECORD = audio_probe(raw_tones=True)


def receive_level(name):
    # Send digital tones only into the other side of the virtual loopback.
    series = [round(6000 * math.sin(2 * math.pi * FREQ[name] * i / RATE)) for i in range(RATE)]
    data = struct.pack(f"<{RATE}h", *series) * 4
    received = remote(name, RECORD, data, 12)
    if len(received) != 5 * RATE * 2:
        raise RuntimeError("Short virtual capture")
    samples = struct.unpack(f"<{RATE * 5}h", received)[RATE * 2:RATE * 4]
    return math.sqrt(sum(x*x for x in samples) / len(samples))


def measure():
    with ThreadPoolExecutor(max_workers=2) as pool:
        return dict(zip(NAMES, pool.map(receive_level, NAMES)))


def toggle(name, wanted, folder):
    expect(name, "active")
    width, height = snapshot(name, folder, f"before-{int(wanted)}")
    if (width, height) not in {(720, 1600), (1080, 2400)}:
        raise ValueError("Use the standard mobile panel")
    code = 'journalctl -b _SYSTEMD_USER_UNIT=akita-calls.service -o cat --no-pager | grep "^AKITA_MUTE $id "'
    before = remote(name, code + " | wc -l").strip()
    control(name, "--tap", round(width * .865), round(height * .088))
    deadline = time.monotonic() + 4
    while time.monotonic() < deadline:
        events = remote(name, code + " | tail -n +1").splitlines()
        if len(events) > int(before) and events[-1].split()[-1] == str(int(wanted)).encode():
            return
        time.sleep(.15)
    raise RuntimeError("No new mute-state acknowledgement")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("lab", type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    lab = args.lab.resolve(strict=True)
    require_private(lab)
    if not all((lab / n / "qmp.sock").is_socket() for n in NAMES):
        parser.error("Run both private guests with --mobile first")
    os.chdir(lab)
    ssh_config(lab)
    with call(), tempfile.TemporaryDirectory() as tmp:
        initial = measure()
        toggle("one", True, Path(tmp))
        muted = measure()
        toggle("one", False, Path(tmp))
        restored = measure()
        for name in NAMES:
            levels = [round(stage[name], 2) for stage in (initial, muted, restored)]
            print(f"{name} received RMS before, during and after mute: {levels}")
        if min(*initial.values(), *restored.values(), muted["one"]) < 500:
            raise RuntimeError("Expected a live reverse path and both unmuted directions")
        if muted["two"] > min(initial["two"], restored["two"]) / 100:
            raise RuntimeError("Outgoing signal attenuation was less than 40 dB")
    print("Mute suppressed outgoing virtual audio. Reverse audio continued and unmute restored both directions.")


if __name__ == "__main__":
    main()
