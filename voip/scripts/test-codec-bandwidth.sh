#!/bin/sh
# Compare PCMU and low-bitrate mono Opus over isolated 48 kbit/s veth caps.
set -eu
umask 077
state_dir=${XDG_STATE_HOME:-$HOME/.local/state}
lab=${VOIP_LAB_DIR:-$state_dir/akita-voip/codec-bandwidth}
script_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
generator="$script_dir/make-stimuli.py"
validator="$script_dir/validate-codec-bandwidth.py"
ip=/usr/sbin/ip tc=/usr/sbin/tc baresip=/usr/bin/baresip
for path in "$ip" "$tc" "$baresip" "$generator" "$validator"; do
  [ -e "$path" ] || { echo "Required file missing: $path" >&2; exit 2; }
done
sudo -n true || { echo 'Passwordless sudo is required for temporary network namespaces.' >&2; exit 2; }
run_id="codec-$(date +%Y%m%d%H%M%S)-$$"
run_dir="$lab/results/$run_id" stimuli="$lab/stimuli"
mkdir -m 700 -p "$lab/results" "$run_dir" "$stimuli"
chmod 700 "$lab" "$lab/results" "$run_dir" "$stimuli"
speech_mode=$(python3 "$generator" "$stimuli")
[ "$speech_mode" = yes ] || { echo 'espeak-ng synthetic speech is required' >&2; exit 2; }

ns_a="vcodecA_$$" ns_b="vcodecB_$$" va="vca$$" vb="vcb$$"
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
sudo -n "$ip" -n "$ns_a" addr add 10.90.0.1/30 dev eth0
sudo -n "$ip" -n "$ns_b" addr add 10.90.0.2/30 dev eth0
for ns in "$ns_a" "$ns_b"; do
  sudo -n "$ip" -n "$ns" link set lo up
  sudo -n "$ip" -n "$ns" link set eth0 up
  routes=$(sudo -n "$ip" -n "$ns" route show)
  case "$routes" in *default*) echo "Unexpected default route in $ns" >&2; exit 1;; esac
done
for spec in "$ns_a 10.90.0.1 10.90.0.2" "$ns_b 10.90.0.2 10.90.0.1"; do
  set -- $spec
  sudo -n "$ip" netns exec "$1" "$ip" -4 route get "$3" | grep -F 'dev eth0' | grep -F "src $2" >/dev/null || exit 1
done

write_profile() {
  dir=$1 user=$2 local_ip=$3 port=$4 fixture=$5 stimulus_dir=$6 codec=$7 samplerate=$8 bitrate=$9
  mkdir -m 700 -p "$dir/dump"
  module=g711.so; acct_codec=PCMU/8000/1
  [ "$codec" != opus ] || { module=opus.so; acct_codec=opus/48000/2; }
  cat >"$dir/config" <<EOF_CONFIG
module_path             /usr/lib/baresip/modules
module                  uuid.so
module                  aufile.so
module                  sndfile.so
module                  $module
module_app              account.so
module_app              menu.so
sip_listen              $local_ip:$port
audio_player            aufile,$dir/dump/render.wav
audio_source            aufile,$stimulus_dir/$fixture
audio_alert             aufile,$dir/dump/alert.wav
audio_srate             $samplerate
audio_channels          1
audio_level             no
rtcp_enable             yes
snd_path                $dir/dump
EOF_CONFIG
  if [ "$codec" = opus ]; then
    printf 'opus_bitrate            %s\nopus_application        voip\nopus_complexity         8\nopus_cbr                yes\nopus_stereo             no\nopus_sprop_stereo       no\n' "$bitrate" >>"$dir/config"
  fi
  if [ "$codec" = opus ]; then
    printf '<sip:%s@%s:%s>;regint=0;answermode=auto\n' "$user" "$local_ip" "$port" >"$dir/accounts"
  else
    printf '<sip:%s@%s:%s>;regint=0;answermode=auto;audio_codecs=%s\n' "$user" "$local_ip" "$port" "$acct_codec" >"$dir/accounts"
  fi
  chmod 600 "$dir/accounts"
}

run_codec() {
  codec=$1 samplerate=$2 bitrate=$3
  scenario="$run_dir/$codec"
  mkdir -m 700 -p "$scenario/stimuli" "$scenario/alice" "$scenario/bob"
  cp "$stimuli/alice-synthetic.wav" "$stimuli/bob-synthetic.wav" "$scenario/stimuli/"
  mkdir -m 700 -p "$scenario/reference"
  cp "$stimuli/alice-synthetic.wav" "$stimuli/bob-synthetic.wav" "$scenario/reference/"
  if [ "$codec" = opus ]; then
    command -v sox >/dev/null 2>&1 || { echo 'sox is required to upsample fixtures to 48 kHz' >&2; return 1; }
    sox "$scenario/reference/alice-synthetic.wav" -r 48000 "$scenario/stimuli/alice-synthetic.wav"
    sox "$scenario/reference/bob-synthetic.wav" -r 48000 "$scenario/stimuli/bob-synthetic.wav"
  fi
  write_profile "$scenario/alice" alice 10.90.0.1 5060 alice-synthetic.wav "$scenario/stimuli" "$codec" "$samplerate" "$bitrate"
  write_profile "$scenario/bob" bob 10.90.0.2 5062 bob-synthetic.wav "$scenario/stimuli" "$codec" "$samplerate" "$bitrate"
  # Shape only the two namespace veth egress queues, independently.
  sudo -n "$ip" netns exec "$ns_a" "$tc" qdisc add dev eth0 root tbf rate 48kbit burst 12kb latency 200ms
  sudo -n "$ip" netns exec "$ns_b" "$tc" qdisc add dev eth0 root tbf rate 48kbit burst 12kb latency 200ms
  started=$(date +%s)
  sudo -n "$ip" netns exec "$ns_b" "$baresip" -s -n 10.90.0.2 -t 16 -f "$scenario/bob" >"$scenario/bob.log" 2>&1 & pid_b=$!
  sleep 1
  sudo -n "$ip" netns exec "$ns_a" "$baresip" -s -n 10.90.0.1 -t 16 -f "$scenario/alice" -e '/dial sip:bob@10.90.0.2:5062' >"$scenario/alice.log" 2>&1 & pid_a=$!
  status=0
  wait "$pid_a" || status=1
  wait "$pid_b" || status=1
  elapsed=$(( $(date +%s) - started ))
  printf '%s\n' "$elapsed" >"$scenario/elapsed-seconds.txt"
  sudo -n chown -R "$(id -u):$(id -g)" "$scenario"
  sudo -n "$ip" netns exec "$ns_a" "$tc" -s qdisc show dev eth0 >"$scenario/alice-qdisc.txt"
  sudo -n "$ip" netns exec "$ns_b" "$tc" -s qdisc show dev eth0 >"$scenario/bob-qdisc.txt"
  sudo -n "$ip" netns exec "$ns_a" "$tc" qdisc del dev eth0 root
  sudo -n "$ip" netns exec "$ns_b" "$tc" qdisc del dev eth0 root
  [ "$status" -eq 0 ] || return 1
  python3 "$validator" "$scenario" "$codec" >"$scenario/metrics.json" || return 1
  echo "$codec: captured"
}
opus=FAIL
if run_codec opus 48000 16000; then opus=CAPTURED; fi
pcmu=FAIL
if run_codec pcmu 8000 0; then pcmu=CAPTURED; fi
cat >"$run_dir/summary.txt" <<EOF_SUM
isolated two-way codec bandwidth comparison
cap=48 kbit/s TBF per namespace eth0 egress; burst=12 kB; latency=200 ms
namespace A=10.90.0.1/30, namespace B=10.90.0.2/30; no default routes
opus=Opus 48000 Hz mono, configured opus_bitrate=16000 bit/s, application=voip
pcmu=G.711 PCMU 8000 Hz mono (64 kbit/s payload before RTP/IP overhead)
audio=synthetic espeak-ng speech with leading DTMF; file source/sink, no microphone
opus_capture=$opus pcmu_capture=$pcmu
EOF_SUM
cleanup
trap - EXIT
archive="$lab/results/$run_id.tar.gz"
tar -czf "$archive" -C "$lab/results" "$run_id"
chmod 600 "$archive"
echo "opus=$opus pcmu=$pcmu results=$run_dir archive=$archive"
[ "$opus" = CAPTURED ] && [ "$pcmu" = CAPTURED ]
