#!/usr/bin/env python3
"""Check SIP establishment and the two decoded synthetic media directions."""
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
trace = "\n".join((base / f"{name}.log").read_text(errors="replace") for name in ("alice", "bob"))
for address in ("10.89.0.2", "10.89.0.3"):
    if f"c=IN IP4 {address}" not in trace:
        errors.append(f"SDP does not advertise private media address {address}")
for name, pair in (("alice", (770, 1336)), ("bob", (697, 1209))):
    log = (base / f"{name}.log").read_text(errors="replace")
    if "SIP/2.0 401 Unauthorized" not in log:
        errors.append(f"{name}: no Digest authentication challenge observed")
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
        raw = wav.readframes(wav.getnframes())
        if (wav.getnchannels(), rate, wav.getsampwidth()) != (1, 8000, 2):
            errors.append(f"{name}: unexpected decoded WAV format")
            continue
        samples = struct.unpack("<" + "h" * (len(raw) // 2), raw)
    duration = len(samples) / rate
    peak = max((abs(v) for v in samples), default=0)
    voice = samples[round(rate * 2.2):round(rate * 7.8)]
    rms = math.sqrt(sum(v * v for v in voice) / max(1, len(voice)))
    found = []
    for start in range(0, min(len(samples) - rate // 10, rate * 2), rate // 10):
        frame = samples[start:start + rate // 10]
        levels = []
        for freq in pair:
            real = sum(frame[i] * math.cos(2 * math.pi * freq * i / rate) for i in range(len(frame)))
            imag = sum(frame[i] * math.sin(2 * math.pi * freq * i / rate) for i in range(len(frame)))
            levels.append(2 * math.hypot(real, imag) / len(frame))
        if all(level > 500 for level in levels):
            found.append([round(v) for v in levels])
    if duration < 7.8 or peak < 300 or rms < 600:
        errors.append(f"{name}: missing decoded voice audio (duration={duration:.2f}, peak={peak}, speech_rms={rms:.1f})")
    if not found:
        errors.append(f"{name}: missing peer DTMF pair {pair}")
    checks[name] = {"decoded_seconds": round(duration, 3), "peak": peak,
                    "speech_rms_2.2_to_7.8s": round(rms, 1),
                    "peer_dtmf_hz": list(pair), "peer_dtmf_levels": found[0] if found else []}
if errors:
    print(json.dumps({"status": "FAIL", "errors": errors, "checks": checks}, indent=2))
    raise SystemExit(1)
print(json.dumps({"status": "PASS", "checks": checks}, indent=2))
