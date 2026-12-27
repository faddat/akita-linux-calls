#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Test the UAC2+NCM configfs composite gadget only across USB/IP localhost.
set -euo pipefail

if [[ ${EUID} -ne 0 ]]; then
	printf 'Run as root inside a private network namespace.\n' >&2
	exit 2
fi

audio_test=0
if [[ ${1:-} == --audio-test && $# == 1 ]]; then
	audio_test=1
elif [[ $# -ne 0 ]]; then
	printf 'Usage: %s [--audio-test]\n' "$0" >&2
	exit 2
fi

interfaces=$(ip -o link show | awk -F': ' '$2 !~ /^lo([:@]|$)/ { print $2 }')
if [[ -n $interfaces ]]; then
	printf 'Refusing: network namespace has non-loopback interfaces: %s\n' "$interfaces" >&2
	exit 2
fi
if ss -ltn | grep -q ':3240'; then
	printf 'Refusing: USB/IP port 3240 already has a listener in this namespace.\n' >&2
	exit 2
fi

work_base=${AUDIO_TEST_WORK_BASE:-/work/audio}
work=
gadget=/sys/kernel/config/usb_gadget/akita_uac2_ncm_test
server_pid=
attached=0
loaded=()
audio_pids=()

module_loaded() {
	local name=${1//-/_}
	grep -q "^${name} " /proc/modules
}

load_module() {
	local name=$1
	if ! module_loaded "$name"; then
		modprobe "$name"
		loaded+=("$name")
	fi
}

cleanup() {
	set +e
	for pid in "${audio_pids[@]}"; do kill "$pid" 2>/dev/null; done
	if [[ $attached == 1 ]]; then /usr/sbin/usbip detach --port=0 >/dev/null 2>&1; fi
	if [[ -n $server_pid ]]; then kill "$server_pid" 2>/dev/null; wait "$server_pid" 2>/dev/null; fi
	if [[ -d $gadget ]]; then
		if [[ -n $(cat "$gadget/UDC" 2>/dev/null) ]]; then echo '' > "$gadget/UDC"; fi
		rm -f "$gadget/configs/c.1/uac2.usb0" "$gadget/configs/c.1/ncm.usb0"
		rmdir "$gadget/functions/uac2.usb0" "$gadget/functions/ncm.usb0" 2>/dev/null
		rmdir "$gadget/configs/c.1/strings/0x409" "$gadget/configs/c.1/strings" "$gadget/configs/c.1" 2>/dev/null
		rmdir "$gadget/strings/0x409" "$gadget/strings" "$gadget" 2>/dev/null
	fi
	for ((i=${#loaded[@]}-1; i>=0; i--)); do modprobe -r "${loaded[i]}" 2>/dev/null; done
	if [[ -n $work && ${KEEP_AUDIO_TEST_FILES:-0} != 1 ]]; then rm -rf -- "$work"; fi
}
trap cleanup EXIT INT TERM

if [[ -e $gadget ]]; then
	printf 'Refusing: test gadget path already exists.\n' >&2
	exit 2
fi
mkdir -p -- "$work_base"
work_base=$(realpath -e -- "$work_base")
case "$work_base/" in
	/work/audio/*) ;;
	*) printf 'Refusing: AUDIO_TEST_WORK_BASE must resolve under /work/audio.\n' >&2; exit 2 ;;
esac
work=$(mktemp -d "$work_base/usbip-test.XXXXXX")
ip link set lo up

# These kernel modules and the gadget's UDC exist only inside this Debian VM.
load_module usbip-vudc
load_module vhci-hcd
load_module libcomposite
load_module usb_f_uac2
load_module usb_f_ncm
load_module snd-usb-audio
load_module cdc_ncm

mkdir "$gadget"
echo 0x1d6b > "$gadget/idVendor"
echo 0x0104 > "$gadget/idProduct"
echo 0x0200 > "$gadget/bcdUSB"
echo 0x0100 > "$gadget/bcdDevice"
mkdir -p "$gadget/strings/0x409" "$gadget/configs/c.1/strings/0x409"
echo 0000000000000001 > "$gadget/strings/0x409/serialnumber"
echo 'Linux Gadget Test' > "$gadget/strings/0x409/manufacturer"
echo 'Virtual UAC2 plus NCM' > "$gadget/strings/0x409/product"
echo 'Audio and NCM loopback test' > "$gadget/configs/c.1/strings/0x409/configuration"
echo 100 > "$gadget/configs/c.1/MaxPower"

mkdir "$gadget/functions/uac2.usb0"
echo 3 > "$gadget/functions/uac2.usb0/c_chmask"
echo 48000 > "$gadget/functions/uac2.usb0/c_srate"
echo 2 > "$gadget/functions/uac2.usb0/c_ssize"
echo 3 > "$gadget/functions/uac2.usb0/p_chmask"
echo 48000 > "$gadget/functions/uac2.usb0/p_srate"
echo 2 > "$gadget/functions/uac2.usb0/p_ssize"
echo 0 > "$gadget/functions/uac2.usb0/c_mute_present"
echo 0 > "$gadget/functions/uac2.usb0/p_mute_present"

mkdir "$gadget/functions/ncm.usb0"
echo 02:00:00:00:00:01 > "$gadget/functions/ncm.usb0/dev_addr"
echo 02:00:00:00:00:02 > "$gadget/functions/ncm.usb0/host_addr"
ln -s "$gadget/functions/uac2.usb0" "$gadget/configs/c.1/uac2.usb0"
ln -s "$gadget/functions/ncm.usb0" "$gadget/configs/c.1/ncm.usb0"
echo usbip-vudc.0 > "$gadget/UDC"

# The daemon binds only inside this script's network namespace. That namespace
# is required to have loopback as its sole interface.
/usr/sbin/usbipd --device --ipv4 --tcp-port 3240 >"$work/usbipd-test.log" 2>&1 &
server_pid=$!
for _ in $(seq 1 50); do
	if ss -ltn | grep -q ':3240'; then break; fi
	sleep 0.1
done
ss -ltnp | grep ':3240'
/usr/sbin/usbip list --remote=127.0.0.1
/usr/sbin/usbip attach --remote=127.0.0.1 --device=usbip-vudc.0
attached=1
sleep 1

cat /proc/asound/cards
cat /proc/asound/pcm
ip -br link
/usr/sbin/usbip port

if [[ $audio_test == 1 ]]; then
	python3 - "$work" <<'PY'
import math, struct, sys, wave
from pathlib import Path

root = Path(sys.argv[1])
rate, seconds = 48000, 2
for name, hz in (("phone-tone.wav", 440), ("host-tone.wav", 660)):
    path = root / name
    with wave.open(str(path), "wb") as out:
        out.setnchannels(2); out.setsampwidth(2); out.setframerate(rate)
        frames = bytearray()
        for i in range(rate * seconds):
            value = int(4500 * math.sin(2 * math.pi * hz * i / rate))
            frames.extend(struct.pack("<hh", value, value))
        out.writeframes(frames)
PY
	# Card 0 is the gadget-side virtual PCM; card 1 is the USB host-side card.
	# Captures contain only these generated tones, never a physical microphone.
	arecord -D hw:1,0 -f S16_LE -c 2 -r 48000 -d 3 -t wav "$work/host-capture.wav" >"$work/host-capture.log" 2>&1 &
	audio_pids+=("$!")
	sleep 0.2
	aplay -D hw:0,0 "$work/phone-tone.wav"
	wait "${audio_pids[-1]}"
	audio_pids=()

	arecord -D hw:0,0 -f S16_LE -c 2 -r 48000 -d 3 -t wav "$work/device-capture.wav" >"$work/device-capture.log" 2>&1 &
	audio_pids+=("$!")
	sleep 0.2
	aplay -D hw:1,0 "$work/host-tone.wav"
	wait "${audio_pids[-1]}"
	audio_pids=()

	python3 - "$work" <<'PY'
import math, sys, wave
from pathlib import Path
root = Path(sys.argv[1])
for name in ("host-capture.wav", "device-capture.wav"):
    with wave.open(str(root / name), "rb") as f:
        raw = f.readframes(f.getnframes())
    peak = max((abs(int.from_bytes(raw[i:i+2], "little", signed=True))
                for i in range(0, len(raw), 2)), default=0)
    rms = math.sqrt(sum(int.from_bytes(raw[i:i+2], "little", signed=True) ** 2
                        for i in range(0, len(raw), 2)) / max(1, len(raw) // 2))
    print(f"{name}: frames={len(raw)//4} peak={peak} rms={rms:.1f}")
    if peak < 100 or rms < 50:
        raise SystemExit(f"no synthetic tone detected in {name}")
PY
fi

if [[ ${KEEP_AUDIO_TEST_FILES:-0} == 1 ]]; then
	printf 'Preserved test files in %s\n' "$work"
fi
