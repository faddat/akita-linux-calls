#!/usr/bin/env python3
"""Verify two directional synthetic media captures from one private test run."""
import json
import math
import pathlib
import re
import struct
import sys
import wave

base = pathlib.Path(sys.argv[1])
errors = []
checks = {}
expected = {"alice": (770, 1336), "bob": (697, 1209)}
trace = "\n".join((base / f"{name}.log").read_text(errors="replace") for name in ("alice", "bob"))
for address in ("10.88.0.1", "10.88.0.2"):
    if f"c=IN IP4 {address}" not in trace:
        errors.append(f"SDP does not advertise private media address {address}")

for name, pair in expected.items():
    log = (base / f"{name}.log").read_text(errors="replace")
    if "Call established:" not in log:
        errors.append(f"{name}: no established SIP call")
    if not re.search(r"audio=[1-9][0-9]*/[1-9][0-9]*", log):
        errors.append(f"{name}: no nonzero bidirectional RTP rate")
    enc = list((base / name / "dump").glob("*-enc.wav"))
    dec = list((base / name / "dump").glob("*-dec.wav"))
    if len(enc) != 1 or len(dec) != 1:
        errors.append(f"{name}: expected one encoded and decoded WAV")
        continue
    with wave.open(str(dec[0]), "rb") as wav:
        rate = wav.getframerate()
        data = wav.readframes(wav.getnframes())
        if (wav.getnchannels(), rate, wav.getsampwidth()) != (1, 8000, 2):
            errors.append(f"{name}: unexpected decoded WAV format")
            continue
        samples = struct.unpack("<" + "h" * (len(data) // 2), data)
        duration = len(samples) / rate
        peak = max((abs(value) for value in samples), default=0)
        speech = samples[round(rate * 2.2):round(rate * 7.8)]
        speech_rms = math.sqrt(sum(value * value for value in speech) / max(1, len(speech)))
        if duration < 7.8 or peak < 300 or speech_rms < 600:
            errors.append(f"{name}: missing audio or speech (duration={duration:.2f}, peak={peak}, speech_rms={speech_rms:.1f})")
        frame_len = round(rate * 0.1)
        levels_found = []
        for start in range(0, min(len(samples) - frame_len, rate * 2), frame_len):
            frame = samples[start:start + frame_len]
            levels = []
            for frequency in pair:
                real = sum(frame[i] * math.cos(2 * math.pi * frequency * i / rate) for i in range(len(frame)))
                imag = sum(frame[i] * math.sin(2 * math.pi * frequency * i / rate) for i in range(len(frame)))
                levels.append(2 * math.hypot(real, imag) / len(frame))
            if all(level > 500 for level in levels):
                levels_found.append([round(level) for level in levels])
        if not levels_found:
            errors.append(f"{name}: missing peer DTMF pair {pair}")
        checks[name] = {
            "decoded_seconds": round(duration, 3),
            "peak": peak,
            "speech_rms_2.2_to_7.8s": round(speech_rms, 1),
            "peer_dtmf_hz": list(pair),
            "peer_dtmf_levels": levels_found[0] if levels_found else [],
        }

if errors:
    print(json.dumps({"status": "FAIL", "errors": errors, "checks": checks}, indent=2))
    raise SystemExit(1)
print(json.dumps({"status": "PASS", "checks": checks}, indent=2))
