#!/bin/sh
set -eu
umask 077

command -v ssh >/dev/null 2>&1 || { echo 'ssh is required' >&2; exit 2; }
command -v scp >/dev/null 2>&1 || { echo 'scp is required' >&2; exit 2; }
command -v python3 >/dev/null 2>&1 || { echo 'python3 is required' >&2; exit 2; }

here=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
ssh_config=${VOIP_SSH_CONFIG:-}
[ -n "$ssh_config" ] && [ -r "$ssh_config" ] || {
  echo 'Set VOIP_SSH_CONFIG to the supplied private SSH config file.' >&2
  exit 2
}

alice=akita-one
bob=akita-two
alice_ip=10.77.0.1
bob_ip=10.77.0.2
alice_port=5060
bob_port=5062
run_id="$(date +%Y%m%d%H%M%S)-$$"
remote_base="/tmp/akita-voip-two-guest-$run_id"
out=${VOIP_TEST_DIR:-"${TMPDIR:-/tmp}/akita-voip-two-guest-$run_id"}
mkdir -m 700 -p "$out/alice" "$out/bob"
chmod 700 "$out" "$out/alice" "$out/bob"

ssh_guest() {
  ssh -F "$ssh_config" -o BatchMode=yes -o ConnectTimeout=5 -T "$1" "$2"
}
scp_guest() {
  scp -F "$ssh_config" -o BatchMode=yes "$@"
}

check_guest() {
  host=$1 expected=$2 peer=$3
  info=$(ssh_guest "$host" "set -eu
    command -v baresip >/dev/null
    for module in account.so menu.so uuid.so g711.so aufile.so sndfile.so; do
      test -r /usr/lib/baresip/modules/\$module
    done
    ip -4 -o addr show dev eth1
    ip -4 route get $peer
  ") || { echo "Cannot verify $host; check its SSH alias and private VM state." >&2; return 1; }
  printf '%s\n' "$info"
  printf '%s\n' "$info" | awk -v expected="$expected" '$4 ~ ("^" expected "/") { found=1 } END { exit !found }' || {
    echo "$host eth1 does not have the required $expected address" >&2
    return 1
  }
  printf '%s\n' "$info" | awk -v peer="$peer" -v expected="$expected" '$1 == peer && $0 ~ /dev eth1/ && $0 ~ ("src " expected) { found=1 } END { exit !found }' || {
    echo "$host route to $peer is not through eth1 from $expected" >&2
    return 1
  }
}

# Refuse to start unless the intended secondary NIC and route are present on
# both guests. These exact, private SIP destinations are constants above.
check_guest "$alice" "$alice_ip" "$bob_ip"
check_guest "$bob" "$bob_ip" "$alice_ip"

stimuli="$out/stimuli"
if [ -n "${VOIP_STIMULI_DIR:-}" ]; then
  mkdir -m 700 -p "$stimuli"
  for fixture in alice-synthetic.wav bob-synthetic.wav; do
    [ -r "$VOIP_STIMULI_DIR/$fixture" ] || { echo "Missing private synthetic source: $VOIP_STIMULI_DIR/$fixture" >&2; exit 2; }
    cp "$VOIP_STIMULI_DIR/$fixture" "$stimuli/$fixture"
  done
  speech_mode=${VOIP_STIMULI_SPEECH:-no}
else
  speech_mode=$(python3 "$here/scripts/make-stimuli.py" "$stimuli")
fi

write_profile() {
  local_dir=$1 remote_dir=$2 user=$3 local_ip=$4 local_port=$5 peer_user=$6 peer_ip=$7 peer_port=$8 fixture=$9
  mkdir -m 700 -p "$local_dir/dump"
  cat >"$local_dir/config" <<EOF
module_path             /usr/lib/baresip/modules
module                  uuid.so
module                  aufile.so
module                  sndfile.so
module                  g711.so
module_app              account.so
module_app              menu.so
sip_listen              $local_ip:$local_port
audio_player            aufile,$remote_dir/dump/render.wav
audio_source            aufile,$remote_dir/$fixture
audio_alert             aufile,$remote_dir/dump/alert.wav
audio_srate             8000
audio_channels          1
audio_level             no
rtcp_enable             yes
snd_path                $remote_dir/dump
EOF
  printf '<sip:%s@%s:%s>;regint=0;answermode=auto;audio_codecs=PCMU/8000/1,PCMA/8000/1\n' "$user" "$local_ip" "$local_port" >"$local_dir/accounts"
  chmod 600 "$local_dir/accounts"
}

write_profile "$out/alice" "$remote_base/alice" alice "$alice_ip" "$alice_port" bob "$bob_ip" "$bob_port" alice-synthetic.wav
write_profile "$out/bob" "$remote_base/bob" bob "$bob_ip" "$bob_port" alice "$alice_ip" "$alice_port" bob-synthetic.wav

for endpoint in alice bob; do
  if [ "$endpoint" = alice ]; then host=$alice; else host=$bob; fi
  ssh_guest "$host" "umask 077; mkdir -p '$remote_base/$endpoint/dump'"
  scp_guest "$out/$endpoint/config" "$out/$endpoint/accounts" "$host:$remote_base/$endpoint/"
  scp_guest "$stimuli/$endpoint-synthetic.wav" "$host:$remote_base/$endpoint/$endpoint-synthetic.wav"
done

cleanup() {
  [ -z "${callee_pid:-}" ] || kill "$callee_pid" 2>/dev/null || true
  [ -z "${caller_pid:-}" ] || kill "$caller_pid" 2>/dev/null || true
}
trap cleanup EXIT HUP INT TERM

# Baresip's own timer bounds each remote process. SIP and RTP are each pinned
# to the private secondary address, while SSH only carries process I/O/files.
ssh_guest "$bob" "exec baresip -s -n $bob_ip -t 14 -f '$remote_base/bob'" >"$out/bob.log" 2>&1 &
callee_pid=$!
sleep 1
ssh_guest "$alice" "exec baresip -s -n $alice_ip -t 14 -f '$remote_base/alice' -e '/dial sip:bob@$bob_ip:$bob_port'" >"$out/alice.log" 2>&1 &
caller_pid=$!
wait "$caller_pid" || { echo "Alice Baresip/SSH process failed; logs: $out" >&2; exit 1; }
caller_pid=
wait "$callee_pid" || { echo "Bob Baresip/SSH process failed; logs: $out" >&2; exit 1; }
callee_pid=

scp_guest -r "$bob:$remote_base/bob/dump" "$out/bob/"
scp_guest -r "$alice:$remote_base/alice/dump" "$out/alice/"
ssh_guest "$alice" "rm -rf -- '$remote_base/alice'"
ssh_guest "$bob" "rm -rf -- '$remote_base/bob'"

python3 - "$out" "$speech_mode" <<'PY'
import math
import pathlib
import re
import struct
import sys
import wave

base = pathlib.Path(sys.argv[1])
speech_mode = sys.argv[2] == "yes"
errors = []
tones = {"alice": (770, 1336), "bob": (697, 1209)}
logs = {name: (base / f"{name}.log").read_text(errors="replace") for name in ("alice", "bob")}
trace = "\n".join(logs.values())
for address in ("10.77.0.1", "10.77.0.2"):
    if f"c=IN IP4 {address}" not in trace:
        errors.append(f"SDP did not advertise private RTP address {address}")

for name in ("alice", "bob"):
    log = logs[name]
    local = "10.77.0.1" if name == "alice" else "10.77.0.2"
    if not re.search(rf"eth1:\s+{re.escape(local)}(?:\s|$)", log):
        errors.append(f"{name}: Baresip did not report its private eth1 bind address {local}")
    if not re.search(r"audio=[1-9][0-9]*/[1-9][0-9]*", log):
        errors.append(f"{name}: Baresip did not report nonzero RTP send and receive rates")
    if "Call answered:" not in log and name == "alice":
        errors.append("alice: call was not answered")
    if "Call with sip:" not in log:
        errors.append(f"{name}: SIP call did not terminate cleanly")

    dumps = list((base / name / "dump").rglob("*.wav"))
    enc = [p for p in dumps if p.name.endswith("-enc.wav")]
    dec = [p for p in dumps if p.name.endswith("-dec.wav")]
    if not enc:
        errors.append(f"{name}: missing encoded audio capture")
    if not dec:
        errors.append(f"{name}: missing decoded audio capture")
    for kind, group in (("encoded", enc), ("decoded", dec)):
        for path in group:
            try:
                with wave.open(str(path), "rb") as wav:
                    rate = wav.getframerate()
                    data = wav.readframes(wav.getnframes())
                    if wav.getsampwidth() != 2 or wav.getnchannels() != 1:
                        errors.append(f"{name}: unexpected format in {path.name}")
                        continue
                    samples = struct.unpack("<" + "h" * (len(data) // 2), data)
                    peak = max((abs(x) for x in samples), default=0)
                    if len(samples) < rate * 5 or peak < 300:
                        errors.append(f"{name}: {kind} audio is too short or silent in {path.name}")
                    if kind != "decoded":
                        continue

                    # Each endpoint sends a DTMF marker first, then a
                    # synthesized speech phrase. Verify both in the far-end
                    # decoded stream instead of trusting SIP status alone.
                    found_tone = False
                    frame_len = round(rate * 0.08)
                    for start in range(0, min(len(samples) - frame_len, rate * 2), frame_len):
                        frame = samples[start : start + frame_len]
                        levels = []
                        for frequency in tones[name]:
                            real = sum(frame[i] * math.cos(2 * math.pi * frequency * i / rate) for i in range(len(frame)))
                            imag = sum(frame[i] * math.sin(2 * math.pi * frequency * i / rate) for i in range(len(frame)))
                            levels.append(2 * math.hypot(real, imag) / len(frame))
                        if all(level > 500 for level in levels):
                            found_tone = True
                            break
                    if not found_tone:
                        errors.append(f"{name}: decoded stream lacks far-end DTMF pair {tones[name]}")

                    if speech_mode:
                        speech = samples[round(rate * 2.2) : round(rate * 4.4)]
                        speech_rms = math.sqrt(sum(sample * sample for sample in speech) / max(1, len(speech)))
                        if speech_rms < 600:
                            errors.append(f"{name}: decoded synthetic speech segment is missing or silent (RMS={speech_rms:.1f})")
            except (OSError, EOFError, struct.error) as exc:
                errors.append(f"{name}: cannot inspect {kind} audio {path}: {exc}")

if errors:
    for error in errors:
        print("FAIL:", error, file=sys.stderr)
    print(f"Private two-guest logs/captures: {base}", file=sys.stderr)
    raise SystemExit(1)

print("PASS: two Manjaro guests completed SIP and RTP over private eth1; both decoded the peer's synthetic DTMF" + (" and speech" if speech_mode else ""))
print(f"Private two-guest logs/captures: {base}")
PY
