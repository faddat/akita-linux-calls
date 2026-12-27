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
import subprocess
import sys
import time
import wave

from lab import NAMES, require_private, ssh_config
from lab_call import CLOSED, PROBE, STATE, check_tls_progress, expect, remote, snapshot, tap, tls_status

HERE = Path(__file__).resolve().parent
PARTIES = {"one": "alice", "two": "bob"}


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


def run(out, caller, decline, require_tls=False):
    callee = next(n for n in NAMES if n != caller)
    panels = {}
    for name in NAMES:
        expect(name, "idle")
        remote(name, CLOSED)
        panels[name] = snapshot(name, out, "ready")
    baseline = {name: tls_status(name, require_tls) for name in NAMES}
    if len({v is None for v in baseline.values()}) != 1:
        raise RuntimeError("Guest TLS modes differ")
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
        check_tls_progress(name, baseline[name], decline)
    print("Both guests idle, all loopback streams closed.", flush=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("lab", type=Path)
    ap.add_argument("out", type=Path, help="New private output folder")
    ap.add_argument("--require-tls", action="store_true", help="Reject a plain test pair before dialing")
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
    run(out, args.caller, args.decline, args.require_tls)
    if args.stimuli:
        scores = subprocess.check_output([sys.executable, HERE / "speech-check.py", out], text=True)
        (out / "scores.json").write_text(scores)
        print(json.dumps(json.loads(scores), indent=2))


if __name__ == "__main__":
    main()
