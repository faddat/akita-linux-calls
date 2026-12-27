#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Exercise the real GTK call controls on two running diskless lab guests.

Use only with a trusted private lab built by lab.py and synthetic WAVs from
make-stimuli.py. No microphone, physical audio device or external SIP service.
"""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import time
import wave

from lab import NAMES, require_private, ssh_config

HERE = Path(__file__).resolve().parent
PARTIES = {"one": "alice", "two": "bob"}
GUARD = r"""
set -eu
grep -Fxq 'virt eth0 10.0.2.15' /run/akita/transport
test "$(tr -d '\000' </proc/device-tree/compatible)" = linux,dummy-virt
grep -qw 'akita.lab=virt' /proc/cmdline
grep -qw "akita.peer=$id" /proc/cmdline
test "$(cat /sys/class/net/eth1/address)" = "52:54:00:aa:77:0$id"
test -z "$(ip route show default)"
test -z "$(ip -6 route show default)"
test -d /proc/asound/Loopback
test "$(grep -c '^[[:space:]]*[0-9].*\[' /proc/asound/cards)" = 1
pgrep -u handset -f -- "--lab-peer $id$" >/dev/null
"""
STATE = """
journalctl -b _SYSTEMD_USER_UNIT=akita-calls.service -o cat --no-pager |
    grep "^AKITA_STATE $id " | tail -1
"""
# Ensure Baresip itself has both sides running. Supply and receive only on
# the opposite endpoint of snd-aloop. No audio from a host default device.
PROBE = """
for d in c p; do
    grep -qw RUNNING /proc/asound/Loopback/pcm0$d/sub0/status
done
exec runuser -u handset -- bash -ec '
  arecord -q -D hw:Loopback,1,0 -f S16_LE -r 8000 -c 1 -t raw -d 14 &
  rec=$!
  sleep 0.4
  aplay -q -D hw:Loopback,1,0 -t wav -d 12
  wait "$rec"
'
"""
CLOSED = """
# SIP Busy can arrive before the local busy tone finishes playing.
for attempt in {1..40}; do
    busy=0
    for d in c p; do
        for n in 0 1; do
            grep -Fxq closed /proc/asound/Loopback/pcm$n$d/sub0/status || busy=1
        done
    done
    test "$busy" = 0 && exit 0
    sleep 0.1
done
echo "ALSA still open after hangup" >&2
exit 1
"""


def remote(name, code, data=b"", timeout=10):
    i = NAMES.index(name) + 1
    cmd = ["ssh", "-F", "ssh_config", "akita-" + name, f"id={i}\n" + GUARD + code]
    result = subprocess.run(cmd, input=data, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)
    if result.returncode:
        raise RuntimeError(f"{name} guard or guest check failed ({result.returncode}) {result.stderr[-300:]!r}")
    return result.stdout


def expect(name, wanted, limit=12):
    end = time.monotonic() + limit
    while True:
        current = remote(name, STATE).decode().strip().split()
        if current and current[-1] == wanted:
            print(f"{name} {wanted}", flush=True)
            return
        if time.monotonic() >= end:
            raise TimeoutError(f"{name} expected {wanted}, found {current}")
        time.sleep(0.16)


def control(name, *args):
    subprocess.run([sys.executable, HERE / "display.py", ".", name, *map(str, args)], check=True, timeout=10)


def snapshot(name, out, label):
    frame = out / f"{label}-{name}.png"
    control(name, "--screenshot", frame)
    with frame.open("rb") as png:
        return struct.unpack(">II", png.read(24)[16:24])


def tap(name, size, fraction=0.5):
    w, h = size
    # The primary action is centered 92 logical pixels above the lower edge.
    scale = {(1080, 2400): 3, (720, 1440): 2, (720, 1600): 2}.get(size)
    if scale is None:
        raise ValueError(f"Unsupported virtual panel {size}. Use lab.py --mobile --portrait.")
    control(name, "--tap", round(w*fraction), h-92*scale)


def exercise(name, folder):
    party = PARTIES[name]
    data = (folder / "stimuli" / f"{party}-synthetic.wav").read_bytes()
    audio = remote(name, PROBE, data, 28)
    if len(audio) != 14 * 8000 * 2:
        raise RuntimeError(f"{name} incomplete 14-second recording ({len(audio)} bytes)")
    dest = folder / party / "dump"
    dest.mkdir(parents=True)
    with wave.open(str(dest / f"{party}-dec.wav"), "wb") as wav:
        wav.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
        wav.writeframes(audio)


def prepare(stimuli, folder):
    (folder / "stimuli").mkdir()
    for party in PARTIES.values():
        sample = stimuli / f"{party}-synthetic.wav"
        if sample.is_symlink() or not sample.is_file() or sample.stat().st_size > 400000:
            raise ValueError("Expected small synthetic WAV files from make-stimuli.py")
        with wave.open(str(sample), "rb") as wav:
            if wav.getparams()[:4] != (1, 2, 8000, 160000):
                raise ValueError("Expected 20-second synthetic WAV files from make-stimuli.py")
        shutil.copyfile(sample, folder / "stimuli" / sample.name)


def run(out, caller, decline):
    callee = next(n for n in NAMES if n != caller)
    panels = {}
    for name in NAMES:
        expect(name, "idle")
        remote(name, CLOSED)
        panels[name] = snapshot(name, out, "ready")
    tap(caller, panels[caller])
    expect(callee, "incoming")
    expect(caller, "ringing")
    time.sleep(0.65)
    snapshot(callee, out, "incoming")
    if decline:
        tap(callee, panels[callee], 0.75)
    else:
        tap(callee, panels[callee], 0.25)
        for name in NAMES:
            expect(name, "active")
        try:
            with ThreadPoolExecutor(max_workers=2) as pool:
                jobs = [pool.submit(exercise, name, out) for name in NAMES]
                for job in jobs:
                    job.result()
            # QMP PNG encoding can stop a vCPU for several audio buffers.
            # Capture evidence outside the scored interval, before ending.
            for name in NAMES:
                expect(name, "active")
                snapshot(name, out, "connected")
        finally:
            # Never tap the same position after a remote hangup: that would redial.
            state = remote(caller, STATE).decode().split()
            if state and state[-1] == "active":
                tap(caller, panels[caller])
    for name in NAMES:
        expect(name, "idle")
        remote(name, CLOSED)
        snapshot(name, out, "ended")
    print("Both guests idle, all loopback streams closed.", flush=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("lab", type=Path)
    ap.add_argument("out", type=Path, help="New private output folder")
    ap.add_argument("--caller", choices=NAMES, default="one")
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--decline", action="store_true")
    mode.add_argument("--stimuli", type=Path, help="Run a full synthetic speech call and score it")
    args = ap.parse_args()
    os.umask(0o077)
    lab = args.lab.resolve(strict=True)
    require_private(lab)
    if not all((lab / n / "qmp.sock").is_socket() for n in NAMES):
        ap.error("Start both virtual guests first.")
    out = args.out.resolve()
    out.mkdir(parents=True)
    if args.stimuli:
        prepare(args.stimuli, out)
    os.chdir(lab)
    ssh_config(lab)
    run(out, args.caller, args.decline)
    if args.stimuli:
        scores = subprocess.check_output([sys.executable, HERE / "speech-check.py", out], text=True)
        (out / "scores.json").write_text(scores)
        print(json.dumps(json.loads(scores), indent=2))


if __name__ == "__main__":
    main()
