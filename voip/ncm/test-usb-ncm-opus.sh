#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Two-way synthetic Opus call plus checksummed transfer over dummy_hcd NCM.
set -euo pipefail
umask 077

if [[ ${EUID} -ne 0 ]]; then
  echo 'Run as root in a disposable Debian Linux VM.' >&2
  exit 2
fi

baresip=/usr/bin/baresip
modules=/usr/lib/baresip/modules
for path in "$baresip" "$modules/opus.so" "$modules/aufile.so" "$modules/sndfile.so" "$modules/account.so" "$modules/menu.so" "$modules/uuid.so"; do
  [[ -e $path ]] || { printf 'Missing required Baresip file: %s\n' "$path" >&2; exit 2; }
done
for command in ip modprobe mountpoint python3 espeak-ng sox; do
  command -v "$command" >/dev/null || { printf 'Missing command: %s\n' "$command" >&2; exit 2; }
done

udcs=()
for udc in /sys/class/udc/*; do [[ -e $udc ]] && udcs+=("$udc"); done
if [[ ${#udcs[@]} -ne 0 ]]; then
  echo 'Refusing: a UDC already exists; this harness only uses dummy_hcd.' >&2
  exit 2
fi

state_dir=${XDG_STATE_HOME:-${HOME:-/root}/.local/state}
out=${VOIP_NCM_DIR:-$state_dir/akita-voip/ncm}
run_id="ncm-opus-$(date +%Y%m%d%H%M%S)-$$"
run_dir="$out/results/$run_id"
mkdir -p "$run_dir"
chmod 700 "$out" "$out/results" "$run_dir"
configfs=/sys/kernel/config
gadget="$configfs/usb_gadget/akita_ncm_opus_$$"
phone_ns="ncmph$$" host_ns="ncmho$$"
initial_modules=$(awk '{ print $1 }' /proc/modules)
initial_links=$(ip -o link show | sed -E 's/^[0-9]+: ([^:@]+).*/\1/' | sort)
mounted_configfs=0 created_gadget=0 created_phone=0 created_host=0
baresip_phone= baresip_host= transfer_pid= sender_pid=

module_loaded() { grep -q "^${1//-/_} " /proc/modules; }
module_was_present() { grep -qx "${1//-/_}" <<< "$initial_modules"; }
cleanup() {
  set +e
  for ns in "$phone_ns" "$host_ns"; do
    for pid in $(ip netns pids "$ns" 2>/dev/null); do kill -TERM "$pid" 2>/dev/null; done
  done
  for pid in ${baresip_phone:-} ${baresip_host:-} ${transfer_pid:-} ${sender_pid:-}; do kill -TERM "$pid" 2>/dev/null; done
  for pid in ${baresip_phone:-} ${baresip_host:-} ${transfer_pid:-} ${sender_pid:-}; do wait "$pid" 2>/dev/null; done
  if (( created_gadget )) && [[ -d $gadget ]]; then
    [[ -z $(cat "$gadget/UDC" 2>/dev/null) ]] || echo '' > "$gadget/UDC"
    rm -f "$gadget/configs/c.1/ncm.usb0"
    rmdir "$gadget/functions/ncm.usb0" 2>/dev/null
    rmdir "$gadget/configs/c.1/strings/0x409" "$gadget/configs/c.1/strings" "$gadget/configs/c.1" 2>/dev/null
    rmdir "$gadget/strings/0x409" "$gadget/strings" "$gadget" 2>/dev/null
  fi
  (( created_phone )) && ip netns del "$phone_ns" 2>/dev/null
  (( created_host )) && ip netns del "$host_ns" 2>/dev/null
  (( mounted_configfs )) && umount "$configfs" 2>/dev/null
  for module in cdc_mbim cdc_wdm cdc_ncm cdc_ether usbnet usb_f_ncm u_ether libcomposite dummy_hcd; do
    if ! module_was_present "$module" && module_loaded "$module"; then modprobe -r "$module" 2>/dev/null; fi
  done
}
trap cleanup EXIT
trap 'exit 130' HUP INT TERM

[[ ! -e $gadget ]] || { echo 'Refusing: gadget path already exists.' >&2; exit 2; }
ip netns add "$phone_ns"; created_phone=1
ip netns add "$host_ns"; created_host=1
modprobe dummy_hcd
modprobe libcomposite
modprobe usb_f_ncm
modprobe cdc_ncm
udcs=()
for udc in /sys/class/udc/*; do [[ -e $udc ]] && udcs+=("$udc"); done
[[ ${#udcs[@]} -eq 1 && ${udcs[0]##*/} == dummy_udc.0 ]] || {
  echo 'Refusing: expected only virtual dummy_udc.0 after loading dummy_hcd.' >&2; exit 2;
}
if ! mountpoint -q "$configfs"; then mount -t configfs configfs "$configfs"; mounted_configfs=1; fi

mkdir "$gadget"; created_gadget=1
printf '0x1d6b\n' > "$gadget/idVendor"
printf '0x0104\n' > "$gadget/idProduct"
mkdir -p "$gadget/strings/0x409" "$gadget/configs/c.1/strings/0x409"
printf 'Linux\n' > "$gadget/strings/0x409/manufacturer"
printf 'Akita RAM lab\n' > "$gadget/strings/0x409/product"
printf 'CDC NCM\n' > "$gadget/configs/c.1/strings/0x409/configuration"
mkdir "$gadget/functions/ncm.usb0"
ln -s "$gadget/functions/ncm.usb0" "$gadget/configs/c.1/ncm.usb0"
printf 'dummy_udc.0\n' > "$gadget/UDC"

# Only the two interfaces created by this gadget may be moved into namespaces.
host_if= gadget_if=
for _ in $(seq 1 100); do
  current=$(ip -o link show | sed -E 's/^[0-9]+: ([^:@]+).*/\1/' | sort)
  new_links=$(comm -13 <(printf '%s\n' "$initial_links") <(printf '%s\n' "$current"))
  mapfile -t links <<< "$new_links"
  if [[ ${#links[@]} -eq 2 ]]; then
    for name in "${links[@]}"; do
      driver=
      [[ ! -L /sys/class/net/$name/device/driver ]] || driver=$(basename "$(readlink -f "/sys/class/net/$name/device/driver")")
      if [[ $driver == cdc_ncm ]]; then host_if=$name; else gadget_if=$name; fi
    done
    [[ -n $host_if && -n $gadget_if && $host_if != "$gadget_if" ]] && break
  fi
  host_if= gadget_if=
  sleep 0.1
done
[[ -n $host_if && -n $gadget_if ]] || {
  echo 'Could not identify exactly one host cdc_ncm and one gadget interface.' >&2
  ip -o link show >&2; exit 1;
}
ip link set "$gadget_if" netns "$phone_ns"
ip link set "$host_if" netns "$host_ns"
ip -n "$phone_ns" link set lo up
ip -n "$host_ns" link set lo up
ip -n "$phone_ns" address add 169.254.42.1/16 dev "$gadget_if"
ip -n "$host_ns" address add 169.254.42.2/16 dev "$host_if"
ip -n "$phone_ns" link set "$gadget_if" up
ip -n "$host_ns" link set "$host_if" up
for ns in "$phone_ns" "$host_ns"; do
  [[ -z $(ip -n "$ns" route show default) ]] || { echo "Unexpected default route in $ns" >&2; exit 1; }
done
ip netns exec "$host_ns" ping -n -c 2 -W 2 -I "$host_if" 169.254.42.1 > "$run_dir/ncm-ping.log"

mkdir -m 700 -p "$run_dir/stimuli" "$run_dir/phone/dump" "$run_dir/host/dump"
script_dir=$(cd "$(dirname "$0")" && pwd)
python3 "$script_dir/../scripts/make-stimuli.py" "$run_dir/stimuli" >/dev/null
sox "$run_dir/stimuli/alice-synthetic.wav" -r 48000 "$run_dir/stimuli/phone.wav"
sox "$run_dir/stimuli/bob-synthetic.wav" -r 48000 "$run_dir/stimuli/host.wav"
for profile in phone host; do
  bind=169.254.42.1 port=5060 source=phone.wav account=phone
  [[ $profile != host ]] || { bind=169.254.42.2; port=5062; source=host.wav; account=host; }
  cat > "$run_dir/$profile/config" <<EOF_CONFIG
module_path             /usr/lib/baresip/modules
module                  uuid.so
module                  aufile.so
module                  sndfile.so
module                  opus.so
module_app              account.so
module_app              menu.so
sip_listen              $bind:$port
audio_player            aufile,$run_dir/$profile/dump/render.wav
audio_source            aufile,$run_dir/stimuli/$source
audio_alert             aufile,$run_dir/$profile/dump/alert.wav
audio_srate             48000
audio_channels          1
audio_level             no
rtcp_enable             yes
snd_path                $run_dir/$profile/dump
opus_bitrate            16000
opus_application        voip
opus_complexity         8
opus_cbr                yes
opus_stereo             no
opus_sprop_stereo       no
EOF_CONFIG
  printf '<sip:%s@%s:%s>;regint=0;answermode=auto;audio_codecs=opus/48000/2\n' "$account" "$bind" "$port" > "$run_dir/$profile/accounts"
  chmod 600 "$run_dir/$profile/accounts"
done

# Start both endpoints over NCM, then send an 8 MiB synthetic maintenance
# payload while their direct SIP/Opus call remains active.
ip netns exec "$phone_ns" "$baresip" -s -n 169.254.42.1 -t 18 -f "$run_dir/phone" > "$run_dir/phone.log" 2>&1 & baresip_phone=$!
sleep 0.5
ip netns exec "$host_ns" "$baresip" -s -n 169.254.42.2 -t 18 -f "$run_dir/host" -e '/dial sip:phone@169.254.42.1:5060' > "$run_dir/host.log" 2>&1 & baresip_host=$!

ip netns exec "$phone_ns" python3 - "$run_dir/transfer.bin" "$run_dir/transfer-ready" <<'PY' > "$run_dir/transfer-receiver.log" 2>&1 &
from hashlib import sha256
from pathlib import Path
import socket, sys
payload, ready = map(Path, sys.argv[1:])
payload.write_bytes(bytes((i * 37 + 11) % 256 for i in range(8 * 1024 * 1024)))
digest = sha256(payload.read_bytes()).hexdigest()
server = socket.socket(); server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
server.bind(("169.254.42.1", 39091)); server.listen(1); ready.write_text("ready\n")
conn, _ = server.accept(); total = 0; got = sha256()
with conn:
    while True:
        block = conn.recv(65536)
        if not block: break
        total += len(block); got.update(block)
if total != payload.stat().st_size or got.hexdigest() != digest: raise SystemExit("transfer mismatch")
print(f"NCM_TRANSFER_OK bytes={total} sha256={digest}", flush=True)
PY
transfer_pid=$!
for _ in $(seq 1 100); do [[ -f $run_dir/transfer-ready ]] && break; sleep 0.05; done
[[ -f $run_dir/transfer-ready ]] || { echo 'NCM transfer receiver did not become ready.' >&2; exit 1; }
for _ in $(seq 1 100); do grep -q 'Call established:' "$run_dir/host.log" && break; sleep 0.1; done
grep -q 'Call established:' "$run_dir/host.log" || { echo 'SIP call did not establish.' >&2; tail -60 "$run_dir/host.log" >&2; exit 1; }
ip netns exec "$host_ns" python3 - "$run_dir/transfer.bin" <<'PY' > "$run_dir/transfer-sender.log" 2>&1 &
from pathlib import Path
import socket, sys
data = Path(sys.argv[1]).read_bytes()
with socket.create_connection(("169.254.42.1", 39091), timeout=10) as client:
    client.sendall(data); client.shutdown(socket.SHUT_WR)
print(f"NCM_CLIENT_SENT bytes={len(data)}", flush=True)
PY
sender_pid=$!
wait "$sender_pid"; sender_pid=
wait "$transfer_pid"; transfer_pid=
host_status=0 phone_status=0
wait "$baresip_host" || host_status=$?; baresip_host=
wait "$baresip_phone" || phone_status=$?; baresip_phone=

python3 - "$run_dir" "$host_status" "$phone_status" <<'PY'
import json, math, pathlib, struct, sys, wave
base = pathlib.Path(sys.argv[1]); statuses = list(map(int, sys.argv[2:]))
errors = []; endpoints = {}
trace = "\n".join((base / f"{name}.log").read_text(errors="replace") for name in ("host", "phone"))
for name, peer, tones in (("phone", "169.254.42.2", (770, 1336)), ("host", "169.254.42.1", (697, 1209))):
    log = (base / f"{name}.log").read_text(errors="replace")
    if "Call established:" not in log: errors.append(f"{name}: call not established")
    if "opus/48000/2" not in log: errors.append(f"{name}: Opus codec missing")
    if "stereo=0;sprop-stereo=0" not in log: errors.append(f"{name}: mono Opus SDP missing")
    if f"c=IN IP4 {peer}" not in trace: errors.append(f"{name}: expected NCM peer address absent from SDP")
    decoded = list((base / name / "dump").glob("*-dec.wav")); encoded = list((base / name / "dump").glob("*-enc.wav"))
    if len(decoded) != 1 or len(encoded) != 1:
        errors.append(f"{name}: expected one encoded and decoded WAV"); continue
    with wave.open(str(decoded[0]), "rb") as wav:
        rate, channels, width = wav.getframerate(), wav.getnchannels(), wav.getsampwidth()
        raw = wav.readframes(wav.getnframes())
    if (rate, channels, width) != (48000, 1, 2): errors.append(f"{name}: decoded WAV format is unexpected")
    samples = struct.unpack("<" + "h" * (len(raw) // 2), raw)
    frames = []
    for start in range(0, min(len(samples) - rate // 10, rate * 2), rate // 10):
        frame = samples[start:start + rate // 10]
        levels = []
        for freq in tones:
            re_part = sum(frame[i] * math.cos(2 * math.pi * freq * i / rate) for i in range(len(frame)))
            im_part = sum(frame[i] * math.sin(2 * math.pi * freq * i / rate) for i in range(len(frame)))
            levels.append(2 * math.hypot(re_part, im_part) / len(frame))
        if min(levels) > 350: frames.append([round(v) for v in levels])
    speech = samples[round(rate * 2.2):round(rate * 7.8)]
    rms = math.sqrt(sum(v * v for v in speech) / max(1, len(speech)))
    seconds = len(samples) / rate
    if seconds < 7.8 or rms < 250: errors.append(f"{name}: decoded speech window missing")
    if not frames: errors.append(f"{name}: peer DTMF marker missing")
    endpoints[name] = {"decoded_seconds": round(seconds, 2), "rate_hz": rate, "speech_rms": round(rms, 1), "peer_dtmf_hz": list(tones), "dtmf_levels": frames[0] if frames else []}
transfer = (base / "transfer-receiver.log").read_text(errors="replace")
if "NCM_TRANSFER_OK bytes=8388608 sha256=" not in transfer: errors.append("synthetic maintenance transfer failed")
if statuses != [0, 0]: errors.append(f"Baresip exit statuses were {statuses}")
result = {"status": "FAIL" if errors else "PASS", "media": "direct SIP Opus 48 kHz mono, configured 16 kbit/s CBR", "usb": "configfs NCM over dummy_hcd only", "network": "169.254.42.0/16 isolated namespaces, no default routes", "concurrent_transfer_bytes": 8388608, "errors": errors, "endpoints": endpoints}
(base / "validation.json").write_text(json.dumps(result, indent=2) + "\n")
print(json.dumps(result, indent=2))
if errors: raise SystemExit(1)
PY

printf 'PASS: synthetic Opus call and concurrent checksummed transfer crossed dummy_hcd NCM. Results: %s\n' "$run_dir"
