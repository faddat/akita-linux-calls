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
