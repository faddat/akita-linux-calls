#!/bin/sh
# Isolated Baresip SIP-TLS + DTLS-SRTP identity and media test.
set -eu
umask 077
state_dir=${XDG_STATE_HOME:-$HOME/.local/state}
lab=${VOIP_LAB_DIR:-$state_dir/akita-voip/dtls-srtp}
script_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
generator="$script_dir/make-stimuli.py"
validator="$script_dir/validate-dtls-srtp.py"
ip=/usr/sbin/ip
baresip=/usr/bin/baresip
openssl=/usr/bin/openssl
for path in "$ip" "$baresip" "$openssl" "$generator" "$validator" /usr/lib/baresip/modules/dtls_srtp.so; do
  [ -e "$path" ] || { echo "Required file missing: $path" >&2; exit 2; }
done
sudo -n true || { echo 'Passwordless sudo is required for temporary network namespaces.' >&2; exit 2; }

run_id="dtls-srtp-$(date +%Y%m%d%H%M%S)-$$"
run_dir="$lab/results/$run_id"
stimuli="$lab/stimuli"
certdir="$run_dir/credentials"
mkdir -m 700 -p "$lab/results" "$run_dir" "$stimuli" "$certdir"
chmod 700 "$lab" "$lab/results" "$run_dir" "$stimuli" "$certdir"
speech_mode=$(python3 "$generator" "$stimuli")
[ "$speech_mode" = yes ] || { echo 'espeak-ng synthetic speech is required' >&2; exit 2; }

# Create a short-lived, test-only self-signed Bob certificate. Alice trusts
# only that exact peer certificate (leaf pinning).
"$openssl" req -new -newkey rsa:2048 -sha256 -nodes \
  -subj '/CN=10.91.0.2' -keyout "$certdir/bob.key" -out "$certdir/bob.csr" >/dev/null 2>&1
cat >"$certdir/bob.ext" <<EOF_EXT
basicConstraints=critical,CA:FALSE
keyUsage=critical,digitalSignature,keyEncipherment
extendedKeyUsage=serverAuth
subjectAltName=IP:10.91.0.2
EOF_EXT
"$openssl" x509 -req -sha256 -days 1 -in "$certdir/bob.csr" -signkey "$certdir/bob.key" \
  -extfile "$certdir/bob.ext" -out "$certdir/bob.crt" >/dev/null 2>&1
cat "$certdir/bob.crt" "$certdir/bob.key" >"$certdir/bob.pem"
chmod 600 "$certdir"/*
"$openssl" verify -CAfile "$certdir/bob.crt" -verify_ip 10.91.0.2 "$certdir/bob.crt" >"$certdir/valid-name-check.txt"

ns_a="vdtlsA_$$" ns_b="vdtlsB_$$" va="vda$$" vb="vdb$$"
cleanup() {
  for ns in "$ns_a" "$ns_b"; do
    for pid in $(sudo -n "$ip" netns pids "$ns" 2>/dev/null || true); do sudo -n kill -TERM "$pid" 2>/dev/null || true; done
  done
  sudo -n "$ip" netns del "$ns_a" 2>/dev/null || true
  sudo -n "$ip" netns del "$ns_b" 2>/dev/null || true
}
trap cleanup EXIT
trap 'exit 130' HUP INT TERM
sudo -n "$ip" netns add "$ns_a"
sudo -n "$ip" netns add "$ns_b"
sudo -n "$ip" link add "$va" type veth peer name "$vb"
sudo -n "$ip" link set "$va" netns "$ns_a"
sudo -n "$ip" link set "$vb" netns "$ns_b"
sudo -n "$ip" -n "$ns_a" link set "$va" name eth0
sudo -n "$ip" -n "$ns_b" link set "$vb" name eth0
sudo -n "$ip" -n "$ns_a" addr add 10.91.0.1/30 dev eth0
sudo -n "$ip" -n "$ns_b" addr add 10.91.0.2/30 dev eth0
for ns in "$ns_a" "$ns_b"; do
  sudo -n "$ip" -n "$ns" link set lo up
  sudo -n "$ip" -n "$ns" link set eth0 up
  routes=$(sudo -n "$ip" -n "$ns" route show)
  case "$routes" in *default*) echo "Unexpected default route in $ns" >&2; exit 1;; esac
done

write_profile() {
  dir=$1 user=$2 bind=$3 fixture=$4 certificate=$5 trust=$6
  mkdir -m 700 -p "$dir/dump" "$dir/stimuli"
  cat >"$dir/config" <<EOF_CONFIG
module_path             /usr/lib/baresip/modules
module                  uuid.so
module                  aufile.so
module                  sndfile.so
module                  g711.so
module                  dtls_srtp.so
module_app              account.so
module_app              menu.so
sip_listen              $bind:5060
sip_transports          tls
sip_trans_def           tls
sip_verify_server       yes
audio_player            aufile,$dir/dump/render.wav
audio_source            aufile,$dir/stimuli/$fixture
audio_alert             aufile,$dir/dump/alert.wav
audio_srate             8000
audio_channels          1
audio_level             no
rtcp_enable             yes
snd_path                $dir/dump
EOF_CONFIG
  if [ -n "$certificate" ]; then printf 'sip_certificate         %s\n' "$certificate" >>"$dir/config"; fi
  if [ -n "$trust" ]; then printf 'sip_cafile              %s\n' "$trust" >>"$dir/config"; fi
  printf '<sip:%s@%s;transport=tls>;regint=0;answermode=auto;mediaenc=dtls_srtp;audio_codecs=PCMU/8000/1\n' "$user" "$bind" >"$dir/accounts"
  chmod 600 "$dir/accounts"
}

run_trusted_call() {
  sd="$run_dir/trusted"
  mkdir -m 700 -p "$sd/alice/stimuli" "$sd/bob/stimuli"
  cp "$stimuli/alice-synthetic.wav" "$sd/alice/stimuli/alice-synthetic.wav"
  cp "$stimuli/bob-synthetic.wav" "$sd/bob/stimuli/bob-synthetic.wav"
  write_profile "$sd/alice" alice 10.91.0.1 alice-synthetic.wav '' "$certdir/bob.crt"
  write_profile "$sd/bob" bob 10.91.0.2 bob-synthetic.wav "$certdir/bob.pem" ''
  sudo -n "$ip" netns exec "$ns_b" "$baresip" -s -n 10.91.0.2 -t 14 -f "$sd/bob" >"$sd/bob.log" 2>&1 & pid_b=$!
  sleep 1
  sudo -n "$ip" netns exec "$ns_a" "$baresip" -s -n 10.91.0.1 -t 14 -f "$sd/alice" \
    -e '/dial sip:bob@10.91.0.2:5061;transport=tls' >"$sd/alice.log" 2>&1 & pid_a=$!
  wait "$pid_a" || true
  wait "$pid_b" || true
  sudo -n chown -R "$(id -u):$(id -g)" "$sd"
  python3 "$validator" "$sd" >"$sd/check.json"
}

trusted=FAIL
if run_trusted_call; then trusted=PASS; fi
python3 - "$certdir" <<'PY'
import pathlib, sys
root=pathlib.Path(sys.argv[1])
for name in ("bob.key", "bob.pem"):
    (root/name).unlink(missing_ok=True)
PY
cat >"$run_dir/summary.txt" <<EOF_SUM
isolated SIP TLS identity and DTLS-SRTP media test
trusted_tls_dtls_srtp=$trusted
SIP TLS verification=sip_verify_server yes; exact pinned peer leaf; no permissive fallback
media=DTLS-SRTP; per-run ephemeral DTLS fingerprints signaled only over SIP TLS
authentication_scope=server certificate pin; mutual client authentication is not claimed
namespace A=10.91.0.1/30; namespace B=10.91.0.2/30; no default routes
audio=synthetic file source and dump only; microphone unused
EOF_SUM
cleanup
trap - EXIT
archive="$lab/results/$run_id.tar.gz"
tar -czf "$archive" -C "$lab/results" "$run_id"
chmod 600 "$archive"
echo "trusted_server_tls_dtls_srtp=$trusted results=$run_dir archive=$archive"
[ "$trusted" = PASS ]
