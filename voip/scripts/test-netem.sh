#!/bin/sh
# Run on a Linux host. All test traffic lives in
# two temporary namespaces joined by a veth pair with no default routes.
set -eu
umask 077

state_dir=${XDG_STATE_HOME:-$HOME/.local/state}
lab=${VOIP_LAB_DIR:-$state_dir/akita-voip/resilience}
script_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
generator="$script_dir/make-stimuli.py"
validator="$script_dir/validate-netem.py"
ip=/usr/sbin/ip
tc=/usr/sbin/tc
baresip=/usr/bin/baresip

for path in "$ip" "$tc" "$baresip" "$generator" "$validator"; do
  [ -x "$path" ] || { echo "Required executable missing: $path" >&2; exit 2; }
done
sudo -n true || { echo 'Passwordless sudo is required for temporary network namespaces.' >&2; exit 2; }

run_id="netem-$(date +%Y%m%d%H%M%S)-$$"
run_dir="$lab/results/$run_id"
stimuli="$lab/stimuli"
mkdir -m 700 -p "$lab/results" "$run_dir" "$stimuli"
chmod 700 "$lab" "$lab/results" "$run_dir" "$stimuli"
speech_mode=$(python3 "$generator" "$stimuli")
[ "$speech_mode" = yes ] || { echo 'espeak-ng speech generation unavailable' >&2; exit 2; }

ns_a="voipa_$$"
ns_b="voipb_$$"
veth_a="vpa$$"
veth_b="vpb$$"
cleanup() {
  for ns in "$ns_a" "$ns_b"; do
    for pid in $(sudo -n "$ip" netns pids "$ns" 2>/dev/null || true); do
      sudo -n kill -TERM "$pid" 2>/dev/null || true
    done
  done
  sudo -n "$ip" netns del "$ns_a" 2>/dev/null || true
  sudo -n "$ip" netns del "$ns_b" 2>/dev/null || true
}
trap cleanup EXIT
trap 'exit 130' HUP INT TERM

sudo -n "$ip" netns add "$ns_a"
sudo -n "$ip" netns add "$ns_b"
sudo -n "$ip" link add "$veth_a" type veth peer name "$veth_b"
sudo -n "$ip" link set dev "$veth_a" netns "$ns_a"
sudo -n "$ip" link set dev "$veth_b" netns "$ns_b"
sudo -n "$ip" -n "$ns_a" link set dev "$veth_a" name eth0
sudo -n "$ip" -n "$ns_b" link set dev "$veth_b" name eth0
sudo -n "$ip" -n "$ns_a" addr add 10.88.0.1/30 dev eth0
sudo -n "$ip" -n "$ns_b" addr add 10.88.0.2/30 dev eth0
sudo -n "$ip" -n "$ns_a" link set lo up
sudo -n "$ip" -n "$ns_b" link set lo up
sudo -n "$ip" -n "$ns_a" link set eth0 up
sudo -n "$ip" -n "$ns_b" link set eth0 up

for entry in "$ns_a 10.88.0.1 10.88.0.2" "$ns_b 10.88.0.2 10.88.0.1"; do
  set -- $entry
  ns=$1 local_ip=$2 peer_ip=$3
  routes=$(sudo -n "$ip" -n "$ns" route show)
  case "$routes" in *default*) echo "Unexpected default route in $ns: $routes" >&2; exit 1;; esac
  sudo -n "$ip" netns exec "$ns" "$ip" -4 route get "$peer_ip" | grep -F 'dev eth0' | grep -F "src $local_ip" >/dev/null || {
    echo "$ns does not route its peer through eth0" >&2; exit 1;
  }
done

write_profile() {
  dir=$1 user=$2 local_ip=$3 port=$4 fixture=$5 stimulus_dir=$6
  mkdir -m 700 -p "$dir/dump"
  cat >"$dir/config" <<EOF_CONFIG
module_path             /usr/lib/baresip/modules
module                  uuid.so
module                  aufile.so
module                  sndfile.so
module                  g711.so
module_app              account.so
module_app              menu.so
sip_listen              $local_ip:$port
audio_player            aufile,$dir/dump/render.wav
audio_source            aufile,$stimulus_dir/$fixture
audio_alert             aufile,$dir/dump/alert.wav
audio_srate             8000
audio_channels          1
audio_level             no
rtcp_enable             yes
snd_path                $dir/dump
EOF_CONFIG
  printf '<sip:%s@%s:%s>;regint=0;answermode=auto;audio_codecs=PCMU/8000/1,PCMA/8000/1\n' "$user" "$local_ip" "$port" >"$dir/accounts"
  chmod 600 "$dir/accounts"
}

run_scenario() {
  scenario=$1
  scenario_dir="$run_dir/$scenario"
  mkdir -m 700 -p "$scenario_dir/stimuli" "$scenario_dir/alice" "$scenario_dir/bob"
  cp "$stimuli/alice-synthetic.wav" "$scenario_dir/stimuli/alice-synthetic.wav"
  cp "$stimuli/bob-synthetic.wav" "$scenario_dir/stimuli/bob-synthetic.wav"
  write_profile "$scenario_dir/alice" alice 10.88.0.1 5060 alice-synthetic.wav "$scenario_dir/stimuli"
  write_profile "$scenario_dir/bob" bob 10.88.0.2 5062 bob-synthetic.wav "$scenario_dir/stimuli"

  sudo -n "$ip" netns exec "$ns_b" "$baresip" -s -n 10.88.0.2 -t 14 -f "$scenario_dir/bob" >"$scenario_dir/bob.log" 2>&1 &
  pid_b=$!
  sleep 1
  sudo -n "$ip" netns exec "$ns_a" "$baresip" -s -n 10.88.0.1 -t 14 -f "$scenario_dir/alice" -e '/dial sip:bob@10.88.0.2:5062' >"$scenario_dir/alice.log" 2>&1 &
  pid_a=$!

  status=0
  wait "$pid_a" || status=1
  pid_a=
  wait "$pid_b" || status=1
  pid_b=
  sudo -n chown -R "$(id -u):$(id -g)" "$scenario_dir"
  sudo -n "$ip" netns exec "$ns_a" "$tc" -s qdisc show dev eth0 >"$scenario_dir/alice-qdisc.txt"
  sudo -n "$ip" netns exec "$ns_b" "$tc" -s qdisc show dev eth0 >"$scenario_dir/bob-qdisc.txt"
  [ "$status" -eq 0 ] || return 1
  python3 "$validator" "$scenario_dir" >"$scenario_dir/basic-check.json" || return 1
  echo "$scenario: PASS"
}

baseline=FAIL
if run_scenario baseline; then baseline=PASS; else echo 'baseline: FAIL'; fi

# 80 ms one-way delay, 10 ms jitter and 1% loss in both directions. Each
# qdisc applies only to its namespace veth egress; no host NIC is touched.
sudo -n "$ip" netns exec "$ns_a" "$tc" qdisc add dev eth0 root netem delay 80ms 10ms loss 1%
sudo -n "$ip" netns exec "$ns_b" "$tc" qdisc add dev eth0 root netem delay 80ms 10ms loss 1%
impaired=FAIL
if run_scenario impaired; then impaired=PASS; else echo 'impaired: FAIL'; fi

cat >"$run_dir/summary.txt" <<EOF_SUMMARY
private namespace/veth VoIP resilience test
baseline=$baseline
impaired=$impaired
impairment=80ms one-way delay, 10ms jitter, 1% egress loss on both isolated veths
namespace A=10.88.0.1/30, namespace B=10.88.0.2/30, no default routes
media=synthetic DTMF plus espeak-ng speech; microphone=unused; capture=none
EOF_SUMMARY
cleanup
trap - EXIT
archive="$lab/results/$run_id.tar.gz"
tar -czf "$archive" -C "$lab/results" "$run_id"
chmod 600 "$archive"
echo "baseline=$baseline impaired=$impaired"
echo "results=$run_dir"
echo "archive=$archive"
[ "$baseline" = PASS ] && [ "$impaired" = PASS ]
