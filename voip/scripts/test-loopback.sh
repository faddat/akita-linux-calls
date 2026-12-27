#!/bin/sh
set -eu
umask 077

command -v baresip >/dev/null 2>&1 || { echo 'baresip is required (pacman -S baresip)' >&2; exit 2; }
command -v python3 >/dev/null 2>&1 || { echo 'python3 is required' >&2; exit 2; }

root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
test_dir=${VOIP_TEST_DIR:-"${TMPDIR:-/tmp}/akita-voip-loopback.$$"}
mkdir -m 700 -p "$test_dir"
chmod 700 "$test_dir"
speech_mode=no
if command -v espeak-ng >/dev/null 2>&1; then speech_mode=yes; fi
cleanup() {
  [ -z "${callee_pid:-}" ] || kill "$callee_pid" 2>/dev/null || true
  [ -z "${caller_pid:-}" ] || kill "$caller_pid" 2>/dev/null || true
}
trap cleanup EXIT HUP INT TERM

python3 - "$test_dir" "$speech_mode" <<'PY'
import io
import math
import pathlib
import subprocess
import struct
import sys
import wave

base = pathlib.Path(sys.argv[1])
speech_mode = sys.argv[2] == "yes"
rate = 8000
tones = {"alice": (697, 1209), "bob": (770, 1336)}
sentences = {
    "alice": "Alice: this synthetic voice is testing the local call. Bob, can you hear this message?",
    "bob": "Bob: yes. I hear Alice clearly, and my synthetic return audio is working.",
}
for name, frequencies in tones.items():
    speech = []
    if speech_mode:
        result = subprocess.run(
            ["espeak-ng", "--stdout", "-s", "145", sentences[name]],
            check=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        )
        with wave.open(io.BytesIO(result.stdout), "rb") as source:
            channels = source.getnchannels()
            width = source.getsampwidth()
            source_rate = source.getframerate()
            raw = source.readframes(source.getnframes())
        if channels != 1 or width != 2:
            speech_mode = False
        else:
            source_samples = struct.unpack("<" + "h" * (len(raw) // 2), raw)
            speech = [source_samples[min(len(source_samples) - 1, round(i * source_rate / rate))] for i in range(round(len(source_samples) * rate / source_rate))]
    tone = [int(2600 * math.sin(2 * math.pi * frequencies[0] * i / rate) + 2600 * math.sin(2 * math.pi * frequencies[1] * i / rate)) for i in range(rate * 2)]
    silence = [0] * (rate // 10)
    voice = speech if speech else tone
    samples = (tone + silence + voice + silence) * 3
    samples = (samples + [0] * (rate * 20))[: rate * 20]
    path = base / f"{name}-tx.wav"
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(struct.pack("<" + "h" * len(samples), *samples))
print("Synthetic espeak-ng speech included" if speech_mode else "espeak-ng unavailable; using repeated DTMF dual-tone WAVs")
PY

write_config() {
  name=$1 sip_port=$2 source=$3
  dir="$test_dir/$name"
  mkdir -m 700 -p "$dir/dump"
  cat >"$dir/config" <<EOF
module_path             /usr/lib/baresip/modules
module                  uuid.so
module                  aufile.so
module                  sndfile.so
module                  g711.so
module_app              account.so
module_app              menu.so
sip_listen              127.0.0.1:$sip_port
audio_player            aufile,$dir/dump/render.wav
audio_source            aufile,$source
audio_alert             aufile,$dir/dump/alert.wav
audio_srate             8000
audio_channels          1
audio_level             no
rtcp_enable             yes
snd_path                $dir/dump
EOF
  printf '<sip:%s@127.0.0.1:%s>;regint=0;answermode=auto;audio_codecs=PCMU/8000/1,PCMA/8000/1\n' "$name" "$sip_port" >"$dir/accounts"
  chmod 600 "$dir/accounts"
}

write_config alice 5060 "$test_dir/alice-tx.wav"
write_config bob 5062 "$test_dir/bob-tx.wav"

for module in account.so menu.so uuid.so g711.so aufile.so sndfile.so; do
  [ -r "/usr/lib/baresip/modules/$module" ] || {
    echo "Missing Baresip module: $module (check the installed ARM package module set)" >&2
    exit 2
  }
done

baresip -n 127.0.0.1 -f "$test_dir/bob" >"$test_dir/bob.log" 2>&1 &
callee_pid=$!
sleep 1
baresip -n 127.0.0.1 -f "$test_dir/alice" -e '/dial sip:bob@127.0.0.1:5062' >"$test_dir/alice.log" 2>&1 &
caller_pid=$!

# Keep the call up long enough for synthetic speech and DTMF in both directions.
sleep 11
cleanup
wait "$caller_pid" 2>/dev/null || true
wait "$callee_pid" 2>/dev/null || true
caller_pid=
callee_pid=

for log in "$test_dir/alice.log" "$test_dir/bob.log"; do
  if ! grep -q 'receiving from 127.0.0.1:' "$log"; then
    echo "FAIL: RTP did not use loopback in $log" >&2
    echo "See $test_dir for logs and captures" >&2
    exit 1
  fi
done

python3 - "$test_dir" "$speech_mode" <<'PY'
import math
import pathlib
import struct
import sys
import wave

base = pathlib.Path(sys.argv[1])
speech_mode = sys.argv[2] == "yes"
errors = []
tones = {"alice": (770, 1336), "bob": (697, 1209)}

def tone_level(samples, rate, frequency):
    # Estimate the sinusoid amplitude by correlation over one 80 ms frame.
    n = min(len(samples), round(rate * 0.08))
    if n < 100:
        return 0
    real = sum(samples[i] * __import__("math").cos(2 * __import__("math").pi * frequency * i / rate) for i in range(n))
    imag = sum(samples[i] * __import__("math").sin(2 * __import__("math").pi * frequency * i / rate) for i in range(n))
    return 2 * (real * real + imag * imag) ** 0.5 / n

for name in ("alice", "bob"):
    files = list((base / name / "dump").glob("*"))
    enc = [p for p in files if "-enc.wav" in p.name]
    dec = [p for p in files if "-dec.wav" in p.name]
    if not enc:
        errors.append(f"{name}: no encoded call WAV found")
    if not dec:
        errors.append(f"{name}: no decoded call WAV found")
    for kind, group in (("encoded", enc), ("decoded", dec)):
        for path in group:
            try:
                with wave.open(str(path), "rb") as wav:
                    data = wav.readframes(wav.getnframes())
                    width = wav.getsampwidth()
                    samples = struct.unpack("<" + {1: "b", 2: "h", 4: "i"}[width] * (len(data) // width), data)
                    peak = max((abs(x) for x in samples), default=0)
                    if wav.getnframes() < 8000 or peak < 300:
                        errors.append(f"{name}: {kind} capture {path.name} is too short or silent (frames={wav.getnframes()}, peak={peak})")
                    if kind == "decoded":
                        rate = wav.getframerate()
                        if speech_mode:
                            speech = samples[round(rate * 2.2) : round(rate * 4.4)]
                            speech_rms = math.sqrt(sum(x * x for x in speech) / max(1, len(speech)))
                            if speech_rms < 600:
                                errors.append(f"{name}: decoded synthetic speech segment is missing or silent (RMS={speech_rms:.1f})")
                        frame = max(1, round(rate * 0.08))
                        found = False
                        for start in range(0, min(len(samples) - frame, rate * 4), frame):
                            window = samples[start : start + frame]
                            if all(tone_level(window, rate, frequency) > 500 for frequency in tones[name]):
                                found = True
                                break
                        if not found:
                            errors.append(f"{name}: decoded stream lacks expected far-end DTMF pair {tones[name]}")
            except (OSError, EOFError, KeyError, struct.error) as exc:
                errors.append(f"{name}: cannot read {kind} capture {path.name}: {exc}")
if errors:
    for error in errors:
        print("FAIL:", error, file=sys.stderr)
    print(f"Logs and captures: {base}", file=sys.stderr)
    raise SystemExit(1)
print("PASS: local SIP dialog established; DTMF and synthetic audio encoded and decoded at both endpoints")
print(f"Logs and captures: {base}")
PY
