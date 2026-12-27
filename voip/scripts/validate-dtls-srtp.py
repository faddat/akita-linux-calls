#!/usr/bin/env python3
"""Validate supported SIP-TLS server pinning and DTLS-SRTP interoperability."""
import json
import math
import pathlib
import re
import struct
import sys
import wave

base = pathlib.Path(sys.argv[1])
alice = (base / "alice.log").read_text(errors="replace")
bob = (base / "bob.log").read_text(errors="replace")
all_logs = alice + "\n" + bob
errors = []
checks = {}
alice_config = (base / "alice" / "config").read_text(errors="replace")
bob_config = (base / "bob" / "config").read_text(errors="replace")
alice_account = (base / "alice" / "accounts").read_text(errors="replace")
bob_account = (base / "bob" / "accounts").read_text(errors="replace")
pin_match = re.search(r"^sip_cafile\s+(.+)$", alice_config, re.M)
checks["alice_verifies_bobs_pinned_certificate"] = (
    "sip_verify_server       yes" in alice_config
    and bool(pin_match)
    and pathlib.Path(pin_match.group(1).strip()).is_file()
)
certificate_match = re.search(r"^sip_certificate\s+(.+)$", bob_config, re.M)
checks["bob_has_ephemeral_tls_server_certificate"] = (
    bool(certificate_match)
    and pathlib.Path(certificate_match.group(1).strip()).is_file()
)
checks["tls_only_sip_transport"] = all(
    "sip_transports          tls" in config for config in (alice_config, bob_config)
)
checks["dtls_srtp_required_by_both_accounts"] = all(
    "mediaenc=dtls_srtp" in account for account in (alice_account, bob_account)
)
checks["call_established"] = all("Call established:" in log for log in (alice, bob))
checks["tls_via_observed"] = bool(re.search(r"Via: SIP/2\.0/TLS", all_logs, re.I))
checks["dtls_srtp_completed_both_ways"] = all(
    "DTLS-SRTP complete" in log for log in (alice, bob)
)
checks["dtls_fingerprint_verified_both_ways"] = all(
    "fingerprint OK" in log for log in (alice, bob)
)
checks["private_sdp"] = all(
    f"c=IN IP4 {address}" in all_logs for address in ("10.91.0.1", "10.91.0.2")
)
for key, value in checks.items():
    if not value:
        errors.append(f"{key} check failed")

for user, expected_tones in (("alice", (770, 1336)), ("bob", (697, 1209))):
    log = (base / f"{user}.log").read_text(errors="replace")
    if not re.search(r"audio=[1-9][0-9]*/[1-9][0-9]*", log):
        errors.append(f"{user}: no bidirectional RTP rate")
    recordings = list((base / user / "dump").glob("*-dec.wav"))
    if len(recordings) != 1:
        errors.append(f"{user}: expected one decoded call WAV")
        continue
    with wave.open(str(recordings[0]), "rb") as wav:
        channels, rate, width = wav.getnchannels(), wav.getframerate(), wav.getsampwidth()
        raw = wav.readframes(wav.getnframes())
    samples = struct.unpack("<" + "h" * (len(raw) // 2), raw) if width == 2 else ()
    duration = len(samples) / max(1, rate * channels)
    mono = samples[::channels] if channels > 1 else samples
    peak = max((abs(value) for value in mono), default=0)
    frame_len = round(rate * 0.1)
    marker = False
    for start in range(0, min(len(mono) - frame_len, rate * 2), frame_len):
        frame = mono[start:start + frame_len]
        levels = []
        for frequency in expected_tones:
            real = sum(frame[i] * math.cos(2 * math.pi * frequency * i / rate) for i in range(len(frame)))
            imag = sum(frame[i] * math.sin(2 * math.pi * frequency * i / rate) for i in range(len(frame)))
            levels.append(2 * math.hypot(real, imag) / len(frame))
        if all(value > 300 for value in levels):
            marker = True
            break
    if (channels, rate, width) != (1, 8000, 2) or duration < 8 or peak < 200:
        errors.append(f"{user}: invalid decoded file format or duration")
    if not marker:
        errors.append(f"{user}: peer DTMF marker was not decoded")
    checks[f"{user}_decoded_seconds"] = round(duration, 3)
    checks[f"{user}_peer_dtmf"] = marker

result = {
    "status": "PASS" if not errors else "FAIL",
    "scope": "pinned server-authenticated SIP TLS plus DTLS-SRTP; mutual client authentication not asserted",
    "checks": checks,
    "errors": errors,
}
print(json.dumps(result, indent=2))
if errors:
    raise SystemExit(1)
