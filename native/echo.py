#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Send a bounded echo call through two private Manjaro guests.

The synthetic mode has no access to sound devices. Live mode needs a separate
interactive choice and headphones. It writes no voice files.
"""
import argparse
import contextlib
import io
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import threading
import time

from lab import NAMES, require_private, ssh_config
from lab_call import CLOSED, STATE, expect, remote, remote_command, snapshot, tap

# The call itself uses PCM0 on snd-aloop. An independent alsaloop on the
# second VM copies its received samples to the simulated microphone.
AUDIO_READY = r"""
test "$(journalctl -b _SYSTEMD_USER_UNIT=akita-calls.service -o cat --no-pager |
  grep "^AKITA_STATE $id " | tail -1)" = "AKITA_STATE $id active"
for d in c p; do
  grep -qw RUNNING /proc/asound/Loopback/pcm0$d/sub0/status
  grep -Fxq closed /proc/asound/Loopback/pcm1$d/sub0/status
done
"""
BOUNCE = AUDIO_READY + r"""
exec runuser -u handset -- timeout 28 bash -eu -c '
  alsaloop -C hw:Loopback,1,0 -P hw:Loopback,1,0 -f S16_LE -r 8000 -c 1 -t 200000 -S 0     </dev/null >/dev/null &
  task=$!
  trap "kill $task 2>/dev/null || true; wait $task || true" EXIT
  for i in {1..100}; do
    if grep -qw RUNNING /proc/asound/Loopback/pcm1c/sub0/status &&
       grep -qw RUNNING /proc/asound/Loopback/pcm1p/sub0/status; then
      echo READY
      read -r _ || true
      exit 0
    fi
    sleep 0.04
  done
  exit 1
'
"""
EXCHANGE = AUDIO_READY + r"""
exec runuser -u handset -- timeout 23 bash -eu -c '
  audio=(-q -D hw:Loopback,1,0 -f S16_LE -r 8000 -c 1 -t raw --period-time=20000 --buffer-time=160000)
  arecord "${audio[@]}" -d 14 </dev/null &
  rec=$!
  trap "kill $rec 2>/dev/null || true" EXIT
  aplay "${audio[@]}" -d 12
  wait $rec
  trap - EXIT
'
"""


@contextlib.contextmanager
def link(name, code):
    with subprocess.Popen(remote_command(name, code), stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        try:
            yield proc
        finally:
            try:
                proc.stdin.close()
            except BrokenPipeError:
                pass
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.terminate()
                try:
                    proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()


@contextlib.contextmanager
def call():
    with tempfile.TemporaryDirectory() as tmp:
        panels = {}
        for name in NAMES:
            expect(name, "idle")
            remote(name, CLOSED)
            panels[name] = snapshot(name, Path(tmp), "initial")
        tap("one", panels["one"])
        try:
            expect("two", "incoming")
            time.sleep(0.6)
            tap("two", panels["two"], 0.25)
            for name in NAMES:
                expect(name, "active")
            yield
        finally:
            state = remote("one", STATE).decode().split()
            if state and state[-1] in ("ringing", "active", "calling"):
                tap("one", panels["one"])
            for name in NAMES:
                expect(name, "idle")
                remote(name, CLOSED)


class Synthetic:
    """Pace the same 20 ms blocks as a real sound source."""
    def __init__(self, inputs):
        checks = runpy.run_path(str(Path(__file__).with_name("speech-check.py")))
        self.score = checks["score_pair"]
        self.reference = checks["read_pcm"](inputs / "alice-synthetic.wav")
        self.control = checks["read_pcm"](inputs / "bob-synthetic.wav")
        self.received = io.BytesIO()
        self.start = 0.0

    def read(self, index):
        if not index:
            self.start = time.monotonic()
        time.sleep(max(0, self.start + index / 50 - time.monotonic()))
        return self.reference[index*160:(index+1)*160].astype("<i2").tobytes()

    def write(self, chunk):
        self.received.write(chunk)

    def finish(self):
        import numpy as np
        returned = np.frombuffer(self.received.getvalue(), dtype="<i2").astype(float)
        result = self.score(returned, self.reference, self.control)
        print("Synthetic speech passed through both guests and returned.")
        print(json.dumps(result, indent=2))


class Headset:
    """Never construct this adapter unless the operator chooses a live test."""
    def __init__(self):
        import sounddevice as sd
        import soxr
        self.sd = sd
        self.down = soxr.ResampleStream(48000, 8000, 1, dtype="int16", quality="LQ")
        self.up = soxr.ResampleStream(8000, 48000, 1, dtype="int16", quality="LQ")
        self.source = None
        self.sink = None

    def open(self, stack):
        # Opening the microphone is the final step after the VM checks.
        options = dict(samplerate=48000, channels=1, dtype="int16", latency="high")
        self.sink = stack.enter_context(self.sd.OutputStream(**options))
        self.source = stack.enter_context(self.sd.InputStream(**options))
        print("Microphone active for up to 12 seconds. Speak into your headset.", flush=True)

    def read(self, index):
        block, _ = self.source.read(960)
        result = self.down.resample_chunk(block[:, 0], last=index == 599).tobytes()
        if index == 599:
            self.source.stop()
        return result

    def write(self, chunk):
        import numpy as np
        block = np.frombuffer(chunk, dtype="<i2")
        output = self.up.resample_chunk(block)
        if len(output):
            self.sink.write((output // 3).reshape(-1, 1))

    def finish(self):
        print("Headset test ended. No voice recording was saved.")


def run_stream(proc, endpoint):
    # 12 seconds of mono S16_LE, then 2 seconds to drain the return path.
    errors = []

    def receive():
        try:
            for _ in range(14 * 50):
                chunk = proc.stdout.read(320)
                if len(chunk) != 320:
                    raise RuntimeError("Echo ended early")
                endpoint.write(chunk)
        except Exception as exc:
            errors.append(exc)

    reader = threading.Thread(target=receive, daemon=True)
    reader.start()
    try:
        sent = 0
        for i in range(12 * 50):
            if errors:
                raise errors[0]
            buf = endpoint.read(i)
            proc.stdin.write(buf)
            proc.stdin.flush()
            sent += len(buf)
        proc.stdin.close()
        if sent != 12*8000*2:
            raise RuntimeError("Unexpected PCM length")
        reader.join(timeout=6)
        if reader.is_alive() or proc.wait(timeout=2) != 0:
            raise RuntimeError("Timed out waiting for the return path")
        if errors:
            raise errors[0]
    finally:
        if reader.is_alive():
            proc.terminate()
            reader.join(timeout=2)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("lab", type=Path)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--stimuli", type=Path, help="Synthetic WAV folder from make-stimuli.py")
    mode.add_argument("--live-headset", action="store_true", help="Opt in to host microphone and headphone playback")
    args = ap.parse_args()
    os.umask(0o077)
    folder = args.lab.resolve(strict=True)
    require_private(folder)
    if not all((folder / n / "qmp.sock").is_socket() for n in NAMES):
        ap.error("First start your isolated lab with --mobile.")
    if args.live_headset:
        if not sys.stdin.isatty():
            ap.error("A live test requires an interactive terminal.")
        print("Connect headphones to avoid feedback. Start at low volume.")
        print("This sends your default microphone through both local VMs, then plays it back.")
        if input("Type TALK for a 12-second test, or press Return to cancel. ") != "TALK":
            return
        endpoint = Headset()
    else:
        endpoint = Synthetic(args.stimuli)
    os.chdir(folder)
    ssh_config(folder)
    with call(), link("two", BOUNCE) as bob:
        if bob.stdout.readline() != b"READY\n":
            raise RuntimeError("Virtual echo endpoint failed to start")
        with contextlib.ExitStack() as stack:
            if args.live_headset:
                endpoint.open(stack)
            with link("one", EXCHANGE) as alice:
                run_stream(alice, endpoint)
    endpoint.finish()


if __name__ == "__main__":
    main()
