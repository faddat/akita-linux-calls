# SPDX-License-Identifier: GPL-2.0-only
"""Operations restricted to the two in-memory Akita Calls QEMU guests."""
from pathlib import Path
import struct
import subprocess
import sys
import time

from lab import NAMES

HERE = Path(__file__).resolve().parent
GUARD = r"""
set -eu
grep -Fxq 'virt eth0 10.0.2.15' /run/akita/transport
test "$(tr -d '\000' </proc/device-tree/compatible)" = linux,dummy-virt
grep -qw 'akita.lab=virt' /proc/cmdline
grep -qw "akita.peer=$id" /proc/cmdline
test "$(cat /sys/class/net/eth1/address)" = "52:54:00:aa:77:0$id"
test -z "$(ip route show default)"
test -z "$(ip -6 route show default)"
test -d /proc/asound/Loopback
test "$(grep -c '^[[:space:]]*[0-9].*\[' /proc/asound/cards)" = 1
pgrep -u handset -f -- "--lab-peer $id$" >/dev/null
"""
STATE = """
journalctl -b _SYSTEMD_USER_UNIT=akita-calls.service -o cat --no-pager |
    grep "^AKITA_STATE $id " | tail -1
"""


def audio_probe(*, raw_tones=False):
    """Supply and receive only on the test side of snd-aloop in a virtual guest."""
    output = "-t raw -f S16_LE -r 8000 -c 1 -d 4" if raw_tones else "-t wav -d 12"
    duration = 5 if raw_tones else 14
    return f"""
for d in c p; do
    for attempt in {{1..30}}; do
        grep -qw RUNNING /proc/asound/Loopback/pcm0$d/sub0/status && break
        sleep 0.1
    done
    grep -qw RUNNING /proc/asound/Loopback/pcm0$d/sub0/status
done
exec runuser -u handset -- bash -ec '
  arecord -q -D hw:Loopback,1,0 -f S16_LE -r 8000 -c 1 -t raw -d {duration} &
  rec=$!
  sleep 0.4
  aplay -q -D hw:Loopback,1,0 {output}
  wait "$rec"
'
"""


PROBE = audio_probe()
CLOSED = """
# SIP Busy can arrive before the local busy tone finishes playing.
for attempt in {1..40}; do
    busy=0
    for d in c p; do
        for n in 0 1; do
            grep -Fxq closed /proc/asound/Loopback/pcm$n$d/sub0/status || busy=1
        done
    done
    test "$busy" = 0 && exit 0
    sleep 0.1
done
echo "ALSA still open after hangup" >&2
exit 1
"""


def remote_command(name, code):
    i = NAMES.index(name) + 1
    return ["ssh", "-F", "ssh_config", "akita-" + name, f"id={i}\n" + GUARD + code]


def remote(name, code, data=b"", timeout=10):
    result = subprocess.run(remote_command(name, code), input=data, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)
    if result.returncode:
        raise RuntimeError(f"{name} guard or guest check failed ({result.returncode}) {result.stderr[-300:]!r}")
    return result.stdout


def expect(name, wanted, limit=12):
    end = time.monotonic() + limit
    while True:
        current = remote(name, STATE).decode().strip().split()
        if current and current[-1] == wanted:
            print(f"{name} {wanted}", flush=True)
            return
        if time.monotonic() >= end:
            raise TimeoutError(f"{name} expected {wanted}, found {current}")
        time.sleep(0.16)


def control(name, *args):
    subprocess.run([sys.executable, HERE / "display.py", ".", name, *map(str, args)], check=True, timeout=10)


def snapshot(name, out, label):
    frame = out / f"{label}-{name}.png"
    control(name, "--screenshot", frame)
    with frame.open("rb") as png:
        return struct.unpack(">II", png.read(24)[16:24])


def tap(name, size, fraction=0.5):
    w, h = size
    # The primary action is centered 92 logical pixels above the lower edge.
    scale = {(1080, 2400): 3, (720, 1440): 2, (720, 1600): 2}.get(size)
    if scale is None:
        raise ValueError(f"Unsupported virtual panel {size}. Use lab.py --mobile --portrait.")
    control(name, "--tap", round(w*fraction), h-92*scale)


TLS_STATUS = r"""
if ! test -d /run/akita-tls; then
    echo plain
    exit 0
fi
test -s /run/akita-tls/peer.crt
test -s /run/akita-tls/self.pem
ss -H -lntu | awk -v ip="10.77.0.$id:5061" '
    $5 ~ /:506[01]$/ {
        if ($1 == "tcp" && $2 == "LISTEN" && $5 == ip) ok++
        else bad++
    }
    END {exit !(ok == 1 && !bad)}'
journalctl -b _SYSTEMD_USER_UNIT=akita-calls.service -o cat --no-pager |
    awk -v peer="$id" '
        NF == 3 && $1 == "AKITA_TLS" && $2 == peer {count[$3]++}
        END {print count["signaling"]+0, count["fingerprint"]+0, count["audio"]+0}'
"""


def tls_status(name, require=False):
    """Only retrieve the guest's counters for this boot, never the SIP trace."""
    summary = remote(name, TLS_STATUS).strip()
    if summary == b"plain":
        if require:
            raise RuntimeError(f"{name} has no TLS certificate kit")
        return None
    fields = summary.split()
    if len(fields) != 3 or not all(f.isdigit() and len(f) <= 12 for f in fields):
        raise RuntimeError(f"{name} returned an invalid TLS summary")
    return tuple(map(int, fields))


def check_tls_progress(name, previous, declined):
    if previous is None:
        return
    current = tls_status(name, require=True)
    if current[0] <= previous[0]:
        raise RuntimeError(f"{name} missing fresh SIP-over-TLS event")
    if declined:
        if current[2] != previous[2]:
            raise RuntimeError(f"{name} established unexpected audio on decline")
        print(f"{name} TLS signaling, no audio on decline", flush=True)
    else:
        if current[1] <= previous[1] or current[2] <= previous[2]:
            raise RuntimeError(f"{name} missing fresh DTLS fingerprint or SRTP audio event")
        print(f"{name} TLS signaling, verified fingerprint and DTLS-SRTP audio", flush=True)
