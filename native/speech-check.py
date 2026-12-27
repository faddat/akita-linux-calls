#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Compare opposite, decoded synthetic speech against known clean references.

Requires NumPy, SciPy and pystoi. These are reference-based test measurements.
This never reads a sound card, connects to a network, or makes calls.
"""
import argparse
import json
from pathlib import Path
import wave

import numpy as np
from scipy.signal import correlate, correlation_lags
from pystoi import stoi

RATE = 8000
# make-stimuli.py emits 2 s of DTMF and 100 ms silence before synthetic speech.
FIRST = int(2.2 * RATE)
LAST = int(7.8 * RATE)


def read_pcm(path):
    with wave.open(str(path), "rb") as wav:
        if (wav.getnchannels(), wav.getframerate(), wav.getsampwidth()) != (1, RATE, 2):
            raise ValueError(f"Expected 8 kHz mono signed 16-bit PCM in {path.name}")
        if not LAST <= wav.getnframes() <= 60*RATE:
            raise ValueError(f"Expected between 7.8 and 60 s in {path.name}")
        return np.frombuffer(wav.readframes(wav.getnframes()), dtype="<i2").astype(float)


def normalized(x, y):
    a = x - x.mean()
    b = y - y.mean()
    scale = np.linalg.norm(a) * np.linalg.norm(b)
    if scale < 1.0:
        return 0.0
    return float(a @ b / scale)


def marker(audio, low, high):
    # Require a continuous dual-tone region in the leading portion of the call.
    frame = 800
    time = np.arange(frame) / RATE
    basis = np.exp(2j * np.pi * np.outer((low, high), time))
    levels = []
    for offset in range(0, min(4 * RATE, len(audio)-frame), frame):
        chunk = audio[offset:offset + frame]
        levels.append(float(np.min(2 * np.abs(basis @ chunk) / frame)))
    return sum(level > 500 for level in levels)


def score_pair(received, opposite, own):
    speech = opposite[FIRST:LAST]
    if len(speech) != LAST-FIRST or np.std(speech) < 350:
        raise ValueError("Missing synthetic speech")
    # Reject the tone-only fallback before claiming a speech score.
    if max(marker(speech, 697, 1209), marker(speech, 770, 1336)) > 6:
        raise ValueError("Supply speech stimuli from make-stimuli.py with espeak-ng installed")
    delays = correlation_lags(len(received), len(speech))
    valid = (delays >= 0) & (delays + len(speech) <= len(received))
    if not np.any(valid):
        raise ValueError("Incomplete decoded audio")
    corr = correlate(received, speech, method="fft")
    offset = int(delays[valid][np.argmax(corr[valid])])
    aligned = received[offset:offset + len(speech)]
    similarity = float(stoi(speech, aligned, RATE, extended=False))
    far = normalized(speech, aligned)
    local = normalized(own[FIRST:LAST], aligned)
    if not np.isfinite(similarity) or similarity < 0.85 or far < 0.75 or far < abs(local) + 0.5:
        raise ValueError(f"Poor or mismatched speech: STOI={similarity:.4f}, correlation={far:.4f}")
    return {
        "window_start_seconds": offset / RATE,
        "window_seconds": len(speech) / RATE,
        "opposite_correlation": round(far, 5),
        "own_correlation": round(local, 5),
        "stoi": round(similarity, 5),
    }


def analyze(folder):
    inputs = {s: read_pcm(folder / "stimuli" / f"{s}-synthetic.wav") for s in ("alice", "bob")}
    result = {}
    for local, remote, freqs in (("alice", "bob", (770, 1336)), ("bob", "alice", (697, 1209))):
        recordings = list((folder / local / "dump").glob("*-dec.wav"))
        if len(recordings) != 1:
            raise ValueError(f"{local} needs one received WAV")
        output = read_pcm(recordings[0])
        found = marker(output, *freqs)
        if found < 4:
            raise ValueError(f"{local} did not receive the {remote} marker")
        result[f"{remote}_to_{local}"] = dict(
            score_pair(output, inputs[remote], inputs[local]),
            marker_hz=list(freqs), marker_windows=found)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, help="Private two-guest recording directory")
    try:
        print(json.dumps(analyze(parser.parse_args().folder), indent=2, allow_nan=False))
    except (ValueError, OSError, EOFError, wave.Error) as error:
        raise SystemExit(f"FAIL: {error}") from error
