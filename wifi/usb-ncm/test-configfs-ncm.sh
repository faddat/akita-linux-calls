#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Verify Akita init's NCM descriptor on a dummy_hcd-only disposable VM.
set -euo pipefail
umask 077

if [[ ${EUID} -ne 0 ]]; then
  echo 'Run as root in the disposable Debian VM.' >&2
  exit 2
fi

receive_script=
if [[ $# == 2 && $1 == --receiver ]]; then
  receive_script=$2
elif [[ $# -ne 0 ]]; then
  printf 'Usage: %s [--receiver /path/to/native/receive]\n' "$0" >&2
  exit 2
fi

udcs=()
for udc in /sys/class/udc/*; do
  [[ -e $udc ]] && udcs+=("$udc")
done
if [[ ${#udcs[@]} -ne 0 ]]; then
  echo 'Refusing: an existing UDC is present before the test.' >&2
  exit 2
fi

configfs=/sys/kernel/config
gadget="$configfs/usb_gadget/akita_ncm_lab_$$"
phone_ns="ncmph$$"
host_ns="ncmho$$"
work=$(mktemp -d /tmp/akita-ncm.XXXXXX)
initial_modules=$(awk '{ print $1 }' /proc/modules)
server_pid=
configfs_mounted=0
created_gadget=0
created_phone_ns=0
created_host_ns=0

module_loaded() {
  local name=${1//-/_}
  grep -q "^${name} " /proc/modules
}
load_module() {
  local name=$1
  if ! module_loaded "$name"; then
    modprobe "$name"
  fi
}
module_was_present() {
  grep -qx "$1" <<< "$initial_modules"
}

cleanup() {
  set +e
  if [[ -n $server_pid ]]; then kill "$server_pid" 2>/dev/null; wait "$server_pid" 2>/dev/null; fi
  if (( created_gadget )) && [[ -d $gadget ]]; then
    if [[ -n $(cat "$gadget/UDC" 2>/dev/null) ]]; then echo '' > "$gadget/UDC"; fi
    rm -f "$gadget/configs/c.1/ncm.usb0"
    rmdir "$gadget/functions/ncm.usb0" 2>/dev/null
    rmdir "$gadget/configs/c.1/strings/0x409" "$gadget/configs/c.1/strings" "$gadget/configs/c.1" 2>/dev/null
    rmdir "$gadget/strings/0x409" "$gadget/strings" "$gadget" 2>/dev/null
  fi
  if (( created_phone_ns )); then ip netns del "$phone_ns" 2>/dev/null; fi
  if (( created_host_ns )); then ip netns del "$host_ns" 2>/dev/null; fi
  if (( configfs_mounted )); then umount "$configfs" 2>/dev/null; fi
  for name in cdc_mbim cdc_wdm cdc_ncm cdc_ether usbnet usb_f_ncm u_ether libcomposite dummy_hcd; do
    if ! module_was_present "$name" && module_loaded "$name"; then modprobe -r "$name" 2>/dev/null; fi
  done
  rm -rf -- "$work"
}
trap cleanup EXIT INT TERM

if [[ -e $gadget ]] || ip netns list | grep -Eq "(^|[[:space:]])(${phone_ns}|${host_ns})([[:space:]]|$)"; then
  echo 'Refusing: a test object with this unique name already exists.' >&2
  exit 2
fi

load_module dummy_hcd
load_module libcomposite
load_module usb_f_ncm
load_module cdc_ncm
udcs=()
for udc in /sys/class/udc/*; do
  [[ -e $udc ]] && udcs+=("$udc")
done
if [[ ${#udcs[@]} -ne 1 || ${udcs[0]##*/} != dummy_udc.0 ]]; then
  echo 'Refusing: expected the virtual dummy_udc.0 and no other UDC.' >&2
  exit 2
fi
if ! mountpoint -q "$configfs"; then
  mount -t configfs configfs "$configfs"
  configfs_mounted=1
fi

ip netns add "$phone_ns"
created_phone_ns=1
ip netns add "$host_ns"
created_host_ns=1

mkdir "$gadget"
created_gadget=1
printf '0x1d6b\n' > "$gadget/idVendor"
printf '0x0104\n' > "$gadget/idProduct"
mkdir -p "$gadget/strings/0x409" "$gadget/configs/c.1/strings/0x409"
printf 'Linux\n' > "$gadget/strings/0x409/manufacturer"
printf 'Akita RAM lab\n' > "$gadget/strings/0x409/product"
printf 'CDC NCM\n' > "$gadget/configs/c.1/strings/0x409/configuration"
mkdir "$gadget/functions/ncm.usb0"
ln -s "$gadget/functions/ncm.usb0" "$gadget/configs/c.1/ncm.usb0"
printf 'dummy_udc.0\n' > "$gadget/UDC"

# Wait for both data interfaces. The host-side one must bind to cdc_ncm.
host_if=
gadget_if=
for _ in $(seq 1 100); do
  for net in /sys/class/net/*; do
    [[ -e $net ]] || continue
    name=${net##*/}
    [[ $name == lo || $name == enp0s3 ]] && continue
    driver=
    if [[ -L $net/device/driver ]]; then driver=$(basename "$(readlink -f "$net/device/driver")"); fi
    if [[ $driver == cdc_ncm ]]; then host_if=$name; else gadget_if=$name; fi
  done
  if [[ -n $host_if && -n $gadget_if ]]; then
    sleep 0.5
    [[ -e /sys/class/net/$host_if && -e /sys/class/net/$gadget_if ]] && break
  fi
  host_if=
  gadget_if=
  sleep 0.1
done
if [[ -z $host_if || -z $gadget_if || $host_if == "$gadget_if" ]]; then
  echo 'Failed to discover distinct cdc_ncm host and gadget interfaces.' >&2
  ip -o link show >&2
  exit 1
fi

# Move only these new USB data interfaces. The VM NAT interface stays untouched.
ip link set "$gadget_if" netns "$phone_ns"
ip link set "$host_if" netns "$host_ns"
ip -n "$phone_ns" link set lo up
ip -n "$host_ns" link set lo up
ip -n "$phone_ns" address add 169.254.42.1/16 dev "$gadget_if"
ip -n "$host_ns" address add 169.254.42.2/16 dev "$host_if"
ip -n "$phone_ns" link set "$gadget_if" up
ip -n "$host_ns" link set "$host_if" up

if [[ -n $(ip -n "$phone_ns" route show default) || -n $(ip -n "$host_ns" route show default) ]]; then
  echo 'Refusing: a default gateway unexpectedly appeared in an isolated namespace.' >&2
  exit 1
fi

ip netns exec "$host_ns" ping -n -c 3 -W 2 -I "$host_if" 169.254.42.1

python3 - "$work/payload" <<'PY'
from pathlib import Path
import sys
Path(sys.argv[1]).write_bytes(bytes((index * 37 + 11) % 256 for index in range(2 * 1024 * 1024)))
PY

ip netns exec "$phone_ns" python3 - "$work/payload" "$work/ready" <<'PY' >"$work/server.log" 2>&1 &
from hashlib import sha256
from pathlib import Path
import socket, sys
payload_path, ready_path = map(Path, sys.argv[1:])
expected = sha256(payload_path.read_bytes()).hexdigest()
server = socket.socket()
server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
server.bind(("169.254.42.1", 39091))
server.listen(1)
ready_path.write_text("ready\n")
conn, _ = server.accept()
with conn, conn.makefile("rb") as stream:
    digest = sha256()
    total = 0
    while True:
        block = stream.read(65536)
        if not block:
            break
        total += len(block)
        digest.update(block)
if total != payload_path.stat().st_size or digest.hexdigest() != expected:
    raise SystemExit("received data hash or length mismatch")
print(f"NCM_TRANSFER_OK bytes={total} sha256={digest.hexdigest()}", flush=True)
PY
server_pid=$!
for _ in $(seq 1 100); do
  [[ -f $work/ready ]] && break
  kill -0 "$server_pid" 2>/dev/null || { cat "$work/server.log" >&2; echo 'NCM receiver exited early.' >&2; exit 1; }
  sleep 0.05
done
[[ -f $work/ready ]] || { echo 'NCM receiver did not become ready.' >&2; exit 1; }

ip netns exec "$host_ns" python3 - "$work/payload" <<'PY'
from pathlib import Path
import socket, sys
payload = Path(sys.argv[1]).read_bytes()
with socket.create_connection(("169.254.42.1", 39091), timeout=5) as client:
    client.sendall(payload)
    client.shutdown(socket.SHUT_WR)
print(f"NCM_CLIENT_SENT bytes={len(payload)}")
PY
wait "$server_pid"
server_pid=
cat "$work/server.log"

if [[ -n $receive_script ]]; then
  [[ -r $receive_script ]] || { printf 'Cannot read receiver script: %s\n' "$receive_script" >&2; exit 2; }
  "$(dirname "$0")/test-receive-protocol.sh" "$phone_ns" "$host_ns" "$host_if" "$receive_script"
fi

printf 'NCM namespaces: phone=%s@169.254.42.1/16 host=%s@169.254.42.2/16\n' "$gadget_if" "$host_if"
printf 'Default routes: none in either test namespace\n'
printf 'USB UDC: dummy_udc.0 (fully virtual)\n'
