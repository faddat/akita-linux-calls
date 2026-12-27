#!/usr/bin/env python3
"""Collect codec, decoded-signal and isolated-veth TBF measurements."""
import json
import math
import pathlib
import re
import struct
import sys
import wave

base = pathlib.Path(sys.argv[1])
codec = sys.argv[2]
errors = []
checks = {}
expected_codec = "opus/48000/2" if codec == "opus" else "PCMU/8000"
trace = "\n".join((base / f"{name}.log").read_text(errors="replace") for name in ("alice", "bob"))
for address in ("10.90.0.1", "10.90.0.2"):
    if f"c=IN IP4 {address}" not in trace:
        errors.append(f"missing private SDP address {address}")
for name, peer_pair in (("alice", (770, 1336)), ("bob", (697, 1209))):
    log = (base / f"{name}.log").read_text(errors="replace")
    if "Call established:" not in log:
        errors.append(f"{name}: call not established")
    if expected_codec not in log:
        errors.append(f"{name}: expected codec {expected_codec} absent from SIP trace")
    if codec == "opus" and "stereo=0;sprop-stereo=0" not in log:
        errors.append(f"{name}: Opus SDP did not advertise mono operation")
    media_rates = re.findall(r"audio=([0-9]+)/([0-9]+)", log)
    nonzero_rates = [tuple(map(int, pair)) for pair in media_rates if pair != ("0", "0")]
    enc = list((base / name / "dump").glob("*-enc.wav"))
    dec = list((base / name / "dump").glob("*-dec.wav"))
    if len(enc) != 1 or len(dec) != 1:
        errors.append(f"{name}: expected exactly one encoded and decoded WAV")
        continue
    with wave.open(str(dec[0]), "rb") as wav:
        rate, channels, width = wav.getframerate(), wav.getnchannels(), wav.getsampwidth()
        raw = wav.readframes(wav.getnframes())
    expected_format = (1, 48000, 2) if codec == "opus" else (1, 8000, 2)
    if (channels, rate, width) != expected_format:
        errors.append(f"{name}: unexpected WAV format {channels}ch/{rate}Hz/{width}byte")
        continue
    samples = struct.unpack("<" + "h" * (len(raw) // 2), raw)
    duration = len(samples) / rate
    peak = max((abs(v) for v in samples), default=0)
    speech = samples[round(rate * 2.2):round(rate * 7.8)]
    rms = math.sqrt(sum(v * v for v in speech) / max(1, len(speech)))
    frame_len = round(rate * 0.1)
    found = []
    for start in range(0, min(len(samples) - frame_len, rate * 2), frame_len):
        frame = samples[start:start + frame_len]
        levels = []
        for freq in peer_pair:
            re_part = sum(frame[i] * math.cos(2 * math.pi * freq * i / rate) for i in range(len(frame)))
            im_part = sum(frame[i] * math.sin(2 * math.pi * freq * i / rate) for i in range(len(frame)))
            levels.append(2 * math.hypot(re_part, im_part) / len(frame))
        if all(level > 350 for level in levels):
            found.append([round(v) for v in levels])
    if duration < 7.8 or peak < 200 or rms < 250:
        errors.append(f"{name}: decoded signal missing (duration={duration:.2f}s rms={rms:.1f})")
    if not found:
        errors.append(f"{name}: DTMF marker {peer_pair} was not decoded")
    checks[name] = {"decoded_seconds": round(duration, 3), "decoded_rate_hz": rate,
                    "speech_rms_2.2_to_7.8s": round(rms, 1), "peak": peak,
                    "peer_dtmf_hz": list(peer_pair), "peer_dtmf_levels": found[0] if found else [],
                    "baresip_audio_rate_log_bps": list(nonzero_rates[-1]) if nonzero_rates else None}
qdiscs = {}
for name in ("alice", "bob"):
    text = (base / f"{name}-qdisc.txt").read_text(errors="replace")
    match = re.search(r"Sent\s+(\d+) bytes\s+(\d+) pkt \(dropped (\d+), overlimits (\d+)", text)
    if not match:
        errors.append(f"{name}: no TBF counters found")
    else:
        elapsed_file = base / "elapsed-seconds.txt"
        elapsed = max(1, int(elapsed_file.read_text().strip()))
        qdiscs[name] = {"sent_bytes": int(match.group(1)), "sent_packets": int(match.group(2)),
                        "dropped_packets": int(match.group(3)), "overlimits": int(match.group(4)),
                        "elapsed_seconds": elapsed,
                        "average_kbit_s_including_initial_burst": round(int(match.group(1)) * 8 / elapsed / 1000, 2)}
result = {"status": "FAIL" if errors else "CAPTURED", "codec": codec,
          "errors": errors, "endpoints": checks, "tbf_egress": qdiscs}
print(json.dumps(result, indent=2))
if errors:
    raise SystemExit(1)
