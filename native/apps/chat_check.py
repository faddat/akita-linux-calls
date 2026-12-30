# SPDX-License-Identifier: GPL-2.0-only
"""Check the installed Mobile Chat core between two authenticated QEMU guests."""
import base64
from contextlib import ExitStack
import importlib.util
import ipaddress
from pathlib import Path
import re
import secrets
import shlex
import signal
import subprocess


# Use the same stdio framing, event and receipt checks as the local core tests.
_path = Path(__file__).resolve().parents[2] / "iroh/chat/tests/peers.py"
_spec = importlib.util.spec_from_file_location("chat_test_peers", _path)
peers = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(peers)

PORT = 7788
GUESTS = {"one": 1, "two": 2}

# SSH uses the launcher's freshly pinned, loopback-only control connection.
# The chat protocols themselves run between the two independent eth1 devices.
GUARD = r"""
set -eu
test "$(tr -d '\000' </proc/device-tree/compatible)" = linux,dummy-virt
grep -Fqw 'akita.lab=virt' /proc/cmdline
grep -Fqw "akita.peer=$id" /proc/cmdline
grep -Fxq 'virt eth0 10.0.2.15' /run/akita/transport
test "$(id -u handset)" = 1000
test "$(findmnt -n -o FSTYPE --target /run/user/1000)" = tmpfs
test -x /usr/local/bin/mm-chat
check_lan() {
    test "$(cat /sys/class/net/eth1/address)" = "52:54:00:aa:77:0$id"
    ip -4 -o addr show dev eth1 | grep -Fq " 10.77.0.$id/24 "
    v4=$(ip -4 route show default)
    v6=$(ip -6 route show default)
    test -z "$v4$v6"
    ip -4 route get "10.77.0.$other" | grep -Fq "10.77.0.$other dev eth1 "
}
check_lan
"""

HANDSET = r"""
umask 077
cd /home/handset
mkdir -m 700 "$1"
trap 'rm -f "$1/identity" && rmdir "$1"' EXIT
RUST_LOG=off RUST_BACKTRACE=0 /usr/local/bin/mm-chat --stdio
"""


class Guest(peers.Peer):
    """No host-side chat socket, forwarding or rewriting of invites."""

    def __init__(self, stack, name):
        number = GUESTS[name]
        address = f"10.77.0.{number}"
        directory = "/run/user/1000/chat-check-" + secrets.token_hex(8)
        launch = shlex.join(["runuser", "-u", "handset", "--", "/bin/sh", "-eu", "-c",
                             HANDSET, "chat-check", directory])
        command = (f"id={number}\nother={3 - number}\n" + GUARD + launch
                   + f'\ntest ! -e "{directory}"\ncheck_lan')
        self.process = subprocess.Popen(
            ["ssh", "-F", "ssh_config", "-T", f"akita-{name}", command],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0,
        )
        stack.callback(self.close)
        self.send("start", dir=directory, bind=address, port=PORT)
        event = self.expect("ready", addr=f"{address}:{PORT}")
        self.id, self.invite = event["id"], event["invite"]
        peers.check(re.fullmatch("[0-9a-f]{64}", self.id), "invalid identity")
        peers.check(re.fullmatch(r"mm1\.[A-Za-z0-9_-]{72}", self.invite), "invalid direct invite")
        raw = base64.urlsafe_b64decode(self.invite[4:])
        destination = ipaddress.IPv4Address(address).packed + PORT.to_bytes(2, "big")
        peers.check(len(raw) == 54 and raw[:32].hex() == self.id and raw[32:38] == destination,
                    "invite differs from assigned LAN endpoint")


def run():
    """Called only by preview after both portrait seats have started."""
    previous = signal.signal(signal.SIGALRM, peers.deadline)
    signal.alarm(90)
    phase = "startup"
    try:
        with ExitStack() as stack:
            a, b = (Guest(stack, name) for name in GUESTS)
            peers.check(a.id != b.id, "duplicate identities")
            for caller, listener, tag in ((a, b, 1), (b, a, 3)):
                phase = "decline" if tag == 1 else "reconnect"
                peers.request(caller, listener)
                listener.send("decline", peer=caller.id)
                listener.expect("disconnected", reason="declined")
                caller.expect("disconnected", reason="declined")
                phase = "consent"
                peers.request(caller, listener)
                for peer in (caller, listener):
                    peer.reject("not_connected", "send", tag=tag, text="pending")
                peers.quiet(a, b)
                peers.accept(caller, listener)
                phase = "delivery"
                peers.exchange(caller, listener, tag, "សួស្តី មិត្តភក្តិ! 👋🏽\n\tLine 2 — e\u0301")
                peers.exchange(listener, caller, tag, 'ឆ្លើយតប 🥭\n"quotes" \\ tab\t✅')
                peers.exchange(caller, listener, tag + 1, peers.MAX_TEXT)
                peers.exchange(listener, caller, tag + 1, peers.MAX_TEXT)
                phase = "disconnect"
                peers.end(caller, listener)
                peers.quiet(a, b)
            phase = "shutdown"
            a.stop()
            b.stop()
    except Exception:
        # No exception text, peer events, invites or messages in user-visible output.
        raise RuntimeError(f"Direct LAN chat check failed during {phase}") from None
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)
    print("Direct LAN chat passed consent, decline, two-way UTF-8 and 4096-byte receipts, "
          "reconnect and clean shutdown.", flush=True)
