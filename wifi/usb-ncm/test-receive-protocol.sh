#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Exercise native/receive unchanged through isolated SSH forced-command transport.
set -euo pipefail
umask 077

if [[ ${EUID} -ne 0 || $# -ne 4 ]]; then
  echo "Usage: sudo $0 PHONE_NETNS HOST_NETNS HOST_IFACE /path/to/native/receive" >&2
  exit 2
fi
phone_ns=$1
host_ns=$2
host_if=$3
receive_source=$4
repo_root=$(cd "$(dirname "$0")/../.." && pwd)
board_source=$repo_root/native/board.py
[[ $phone_ns =~ ^[A-Za-z0-9_.-]+$ && $host_ns =~ ^[A-Za-z0-9_.-]+$ && $phone_ns != "$host_ns" && $host_if =~ ^[a-zA-Z][a-zA-Z0-9_.-]{0,14}$ ]] || {
  echo 'Refusing: invalid namespace or interface name.' >&2
  exit 2
}
[[ -x /usr/sbin/chroot && -x $(command -v ssh) && -r $receive_source && -r $board_source ]] || {
  echo 'Refusing: SSH client, chroot, native/receive, or native/board.py is unavailable.' >&2
  exit 2
}
cmp -s "$receive_source" "$repo_root/native/receive" || {
  echo 'Refusing: supplied receiver differs from this tree native/receive.' >&2
  exit 2
}

ip netns exec "$phone_ns" ip -4 -o addr show | grep -q '169\.254\.42\.1/16'
ip netns exec "$host_ns" ip -4 -o addr show | grep -q '169\.254\.42\.2/16'
[[ -z $(ip -n "$phone_ns" route show default) && -z $(ip -n "$host_ns" route show default) ]] || {
  echo 'Refusing: a test namespace has a default route.' >&2
  exit 2
}

work=$(mktemp -d /tmp/akita-receive.XXXXXX)
tool_root=${AKITA_DROPBEAR_TOOL_ROOT:-/}
dropbear_mode=0
if [[ -x $tool_root/usr/sbin/dropbear && -x $tool_root/usr/bin/dropbearkey && -x $tool_root/usr/bin/busybox ]]; then
  dropbear_mode=1
elif [[ ! -x /usr/sbin/sshd ]]; then
  echo 'Refusing: neither packaged Dropbear/BusyBox nor the OpenSSH fallback is available.' >&2
  exit 2
fi
auth_dir=
if (( ! dropbear_mode )); then
  auth_dir=$(mktemp -d /var/lib/akita-receive.XXXXXX)
  chmod 700 "$auth_dir"
fi
chroot_root=$work/root
server_pid=
server_log=$work/server.log
cleanup() {
  set +e
  if [[ -n $server_pid ]]; then kill "$server_pid" 2>/dev/null; wait "$server_pid" 2>/dev/null; fi
  if [[ -n $auth_dir ]]; then rm -rf -- "$auth_dir"; fi
  rm -rf -- "$work"
}
trap cleanup EXIT INT TERM

mkdir -p "$chroot_root/bin" "$chroot_root/dev" "$chroot_root/etc" "$chroot_root/root/.ssh" "$chroot_root/run/akita"
chmod 755 "$chroot_root" "$chroot_root/bin" "$chroot_root/dev" "$chroot_root/etc" "$chroot_root/run" "$chroot_root/run/akita"
install -m 755 "$receive_source" "$chroot_root/bin/receive"

if (( dropbear_mode )); then
  install -D -m 755 "$tool_root/usr/bin/busybox" "$chroot_root/bin/busybox"
  for applet in sh timeout head wc sha256sum mv rm rmdir touch mkdir cat; do
    ln -s busybox "$chroot_root/bin/$applet"
  done
  install -D -m 755 "$tool_root/usr/sbin/dropbear" "$chroot_root/usr/sbin/dropbear"
  install -D -m 755 "$tool_root/usr/bin/dropbearkey" "$chroot_root/usr/bin/dropbearkey"
  for library in libtomcrypt.so.1 libtommath.so.1 libz.so.1 libcrypt.so.1 libgmp.so.10 libc.so.6; do
    install -D -m 755 "$(readlink -f "$tool_root/lib/aarch64-linux-gnu/$library")" \
      "$chroot_root/lib/aarch64-linux-gnu/$library"
  done
  install -D -m 755 "$(readlink -f "$tool_root/lib/ld-linux-aarch64.so.1")" \
    "$chroot_root/lib/ld-linux-aarch64.so.1"
else
  copy_command() {
    local name=$1 source library
    source=$(readlink -f "$(command -v "$name")")
    install -D -m 755 "$source" "$chroot_root/bin/$name"
    while IFS= read -r library; do
      [[ -n $library && -f $library ]] || continue
      install -D -m 755 "$(readlink -f "$library")" "$chroot_root$library"
    done < <(ldd "$source" | awk '{ for (i=1; i<=NF; i++) if ($i ~ /^\//) print $i }' | sort -u)
  }
  for tool in sh timeout head wc sha256sum mv rm rmdir touch mkdir cat; do copy_command "$tool"; done
fi
chmod 755 "$chroot_root/bin/receive"
printf 'root:x:0:0:RAM loader:/root:/bin/sh\n' > "$chroot_root/etc/passwd"
printf 'root:x:0:\n' > "$chroot_root/etc/group"
printf '/bin/sh\n' > "$chroot_root/etc/shells"
mknod -m 666 "$chroot_root/dev/null" c 1 3
mknod -m 666 "$chroot_root/dev/urandom" c 1 9

size=1048576
python3 - "$work/payload" "$size" <<'PY'
from pathlib import Path
import sys
path, size = Path(sys.argv[1]), int(sys.argv[2])
path.write_bytes(bytes((index * 29 + 7) % 256 for index in range(size)))
PY
digest=$(sha256sum "$work/payload" | awk '{print $1}')
printf '%s %s\n' "$size" "$digest" > "$chroot_root/etc/root.spec"
chmod 600 "$chroot_root/etc/root.spec"
cmp "$receive_source" "$chroot_root/bin/receive"

# The client key is generated solely for this run and removed by cleanup.
ssh-keygen -q -t ed25519 -N '' -C akita-receive-test-client -f "$work/client_key"
install -m 600 "$work/client_key" "$work/client"

if (( dropbear_mode )); then
  install -m 600 "$work/client_key.pub" "$chroot_root/root/.ssh/authorized_keys"
  chmod 700 "$chroot_root/root/.ssh"
  chroot "$chroot_root" /usr/bin/dropbearkey -t ed25519 -f /etc/host.dropbear > "$work/keygen.log" 2>&1
  chmod 600 "$chroot_root/etc/host.dropbear"
  host_pub=$(chroot "$chroot_root" /usr/bin/dropbearkey -y -f /etc/host.dropbear |
    awk '/^ssh-ed25519 / { print $1 " " $2; exit }')
  [[ $host_pub == ssh-ed25519\ * ]] || { echo 'Dropbear did not produce an Ed25519 host key.' >&2; exit 1; }
  printf '%s\n' 'Running packaged Dropbear with the native forced-command options.'
else
  read -r key_type key_data key_comment < "$work/client_key.pub"
  printf 'command="/usr/sbin/chroot %s /bin/receive",no-port-forwarding,no-agent-forwarding,no-pty,no-user-rc %s %s %s\n' \
    "$chroot_root" "$key_type" "$key_data" "$key_comment" > "$auth_dir/authorized_keys"
  chmod 600 "$auth_dir/authorized_keys"
  ssh-keygen -q -t ed25519 -N '' -C akita-receive-test-host -f "$work/host_key"
  host_pub=$(awk '{ print $1 " " $2 }' "$work/host_key.pub")
  chmod 600 "$work/host_key"
  printf '%s\n' 'Running OpenSSH ForceCommand as a Dropbear fallback.'
fi
printf '[169.254.42.1]:2222 %s\nakita-private-board %s\n' "$host_pub" "$host_pub" > "$work/known_hosts"
chmod 600 "$work/known_hosts"

if (( ! dropbear_mode )); then
  cat > "$work/sshd_config" <<EOF
AddressFamily inet
ListenAddress 169.254.42.1
Port 2222
PidFile $work/sshd.pid
HostKey $work/host_key
HostKeyAlgorithms ssh-ed25519
AuthorizedKeysFile $auth_dir/authorized_keys
PubkeyAuthentication yes
AuthenticationMethods publickey
PermitRootLogin forced-commands-only
PasswordAuthentication no
KbdInteractiveAuthentication no
UsePAM no
AllowUsers root
PermitTTY no
AllowTcpForwarding no
AllowAgentForwarding no
AllowStreamLocalForwarding no
X11Forwarding no
PermitTunnel no
PermitUserRC no
UseDNS no
LogLevel ERROR
EOF
  chmod 600 "$work/sshd_config"
  sshd -t -f "$work/sshd_config"
fi
if ip netns exec "$phone_ns" ss -ltnH 'sport = :2222' | grep -q .; then
  echo 'Refusing: port 2222 is already listening in the phone test namespace.' >&2
  exit 2
fi
if (( dropbear_mode )); then
  ip netns exec "$phone_ns" chroot "$chroot_root" /usr/sbin/dropbear \
    -F -E -m -s -j -k -l usb0 -p 169.254.42.1:2222 -c /bin/receive \
    -P /run/receiver.pid -r /etc/host.dropbear -W 1048576 -K 10 -I 320 > "$server_log" 2>&1 &
else
  ip netns exec "$phone_ns" /usr/sbin/sshd -D -e -f "$work/sshd_config" > "$server_log" 2>&1 &
fi
server_pid=$!
for _ in $(seq 1 100); do
  kill -0 "$server_pid" 2>/dev/null || { cat "$server_log" >&2; exit 1; }
  ip netns exec "$phone_ns" ss -ltnH 'sport = :2222' | grep -q . && break
  sleep 0.05
done
ip netns exec "$phone_ns" ss -ltnH 'sport = :2222' | grep -q . || {
  cat "$server_log" >&2
  echo 'The test SSH server did not bind in the phone namespace.' >&2
  exit 1
}

ssh_test() {
  ip netns exec "$host_ns" ssh -F /dev/null \
    -o UserKnownHostsFile="$work/known_hosts" \
    -o GlobalKnownHostsFile=/dev/null \
    -o StrictHostKeyChecking=yes \
    -o HostKeyAlgorithms=ssh-ed25519 \
    -o PubkeyAcceptedAlgorithms=ssh-ed25519 \
    -o IdentitiesOnly=yes \
    -o PreferredAuthentications=publickey \
    -o PasswordAuthentication=no \
    -o KbdInteractiveAuthentication=no \
    -o BatchMode=yes \
    -o NumberOfPasswordPrompts=0 \
    -o ConnectTimeout=5 \
    -o ConnectionAttempts=1 \
    -o LogLevel=ERROR \
    -i "$work/client_key" -p 2222 -T root@169.254.42.1 "$@"
}
expect_status() {
  local label=$1 wanted=$2 got
  shift 2
  if "$@" > "$work/$label.out" 2> "$work/$label.err"; then got=0; else got=$?; fi
  if [[ $got -ne $wanted ]]; then
    printf '%s: expected exit %s, got %s\n' "$label" "$wanted" "$got" >&2
    cat "$work/$label.out" "$work/$label.err" >&2
    cat "$server_log" >&2
    return 1
  fi
  if [[ $wanted -eq 0 ]]; then printf '%s: accepted with exit %s\n' "$label" "$got"; else printf '%s: rejected with exit %s\n' "$label" "$got"; fi
}
expect_payload_status() {
  local label=$1 wanted=$2 payload_file=$3 got
  if cat "$payload_file" | ssh_test load-root > "$work/$label.out" 2> "$work/$label.err"; then got=0; else got=$?; fi
  if [[ $got -ne $wanted ]]; then
    printf '%s: expected exit %s, got %s\n' "$label" "$wanted" "$got" >&2
    cat "$work/$label.out" "$work/$label.err" >&2
    cat "$server_log" >&2
    return 1
  fi
  if [[ $wanted -eq 0 ]]; then printf '%s: accepted with exit %s\n' "$label" "$got"; else printf '%s: rejected with exit %s\n' "$label" "$got"; fi
}
assert_uncommitted() {
  [[ ! -e $chroot_root/run/akita/ready && ! -e $chroot_root/run/akita/root.sqfs && ! -e $chroot_root/run/akita/receiving ]] || {
    echo 'Rejected transfer left a partial or committed root behind.' >&2
    return 1
  }
}

expect_status wrong-command 64 ssh_test not-load-root </dev/null
assert_uncommitted
head -c "$((size / 2))" "$work/payload" > "$work/short"
expect_payload_status short 65 "$work/short"
assert_uncommitted
python3 - "$work/payload" "$work/altered" <<'PY'
from pathlib import Path
import sys
payload = bytearray(Path(sys.argv[1]).read_bytes())
payload[len(payload) // 2] ^= 1
Path(sys.argv[2]).write_bytes(payload)
PY
expect_payload_status altered 65 "$work/altered"
assert_uncommitted
cp "$work/payload" "$work/long"
printf '\000' >> "$work/long"
expect_payload_status long 65 "$work/long"
assert_uncommitted

ip netns exec "$host_ns" python3 - "$board_source" "$host_if" "$work/known_hosts" "$work" "$work/payload" <<'PY'
import importlib.util
from pathlib import Path
import subprocess, sys
board_path, iface, known_hosts, work, payload = sys.argv[1:]
spec = importlib.util.spec_from_file_location("akita_board_test", board_path)
board = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(board)
board.require_link(iface)
args = board.ssh_args(Path(known_hosts), True)
assert "-b" in args and args[args.index("-b") + 1] == board.LOCAL
assert args[args.index("-p") + 1] == "2222"
assert "HostKeyAlias=" + board.ALIAS in args
with Path(payload).open("rb") as stream:
    result = subprocess.run(args, cwd=work, stdin=stream, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, timeout=10, check=False)
if result.returncode or result.stdout.strip() != b"AKITA_ROOT_VERIFIED":
    sys.stderr.buffer.write(result.stderr)
    raise SystemExit("board.py upload SSH arguments did not complete the expected receiver protocol")
print("BOARD_LINK_OK driver=cdc_ncm source=169.254.42.2/16 route=direct")
print("BOARD_SSH_ARGS_OK host-key alias pinned; source address fixed; port 2222")
print(result.stdout.decode().strip())
PY
[[ -f $chroot_root/run/akita/ready && ! -e $chroot_root/run/akita/receiving ]]
[[ $(stat -c %s "$chroot_root/run/akita/root.sqfs") == "$size" ]]
printf '%s  %s\n' "$digest" "$chroot_root/run/akita/root.sqfs" | sha256sum -c -
printf 'RECEIVER_COMMIT_OK bytes=%s sha256=%s\n' "$size" "$digest"
if (( dropbear_mode )); then
  echo 'Packaged Dropbear and BusyBox ran the unchanged native/receive in an isolated chroot.'
else
  echo 'OpenSSH ForceCommand substituted for Dropbear; native/receive ran unchanged in an isolated chroot.'
fi
