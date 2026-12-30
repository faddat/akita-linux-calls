# SPDX-License-Identifier: GPL-2.0-only
"""Exercise the installed voice helpers in two live, isolated Phosh guests."""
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

from apps import chat_check


_path = Path(__file__).resolve().parents[2] / "iroh/chat/tests/voice.py"
_spec = importlib.util.spec_from_file_location("chat_test_voice", _path)
voice = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(voice)


# Only the fixed guest helper receives the stdio stream. The handset guard
# reads the guest's own routing state, independently of the root SSH checks.
HANDSET = r"""
umask 077
ulimit -c 0
cd /home/handset
test -x /usr/local/lib/akita/call-preview/mm-chat
test ! -w /usr/local/lib/akita/call-preview/mm-chat
test ! -w /usr/local/lib/akita/call-preview/full_pair.py
check_link() {
    /usr/bin/python3 -IB -c '
import runpy, sys
check = runpy.run_path("/usr/local/lib/akita/call-preview/full_pair.py")["check_link"]
check(sys.argv[1])
' "$1" </dev/null
}
check_link "$2"
mkdir -m 700 "$1"
trap 'rm -f "$1/identity" && rmdir "$1"' EXIT
RUST_LOG=off RUST_BACKTRACE=0 /usr/local/lib/akita/call-preview/mm-chat --stdio
check_link "$2"
"""


class Guest(voice.Peer):
    """The preview pins both SSH host keys and uses a private working directory."""

    def __init__(self, stack, name):
        number = chat_check.GUESTS[name]
        address = f"10.77.0.{number}"
        self.port = chat_check.PORT + number - 1
        directory = "/run/user/1000/silent-check-" + secrets.token_hex(8)
        launch = shlex.join(["runuser", "-u", "handset", "--", "/bin/sh", "-eu", "-c",
                             HANDSET, "silent-check", directory, address])
        command = (f"id={number}\nother={3 - number}\n" + chat_check.GUARD
                   + "systemctl is-active --quiet phosh.service\n"
                   + "test -S /run/user/1000/wayland-0\n" + launch
                   + f'\ntest ! -e "{directory}"\ncheck_lan\nsystemctl is-active --quiet phosh.service')
        self.process = subprocess.Popen(
            ["ssh", "-F", "ssh_config", "-T", f"akita-{name}", command],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0,
        )
        stack.callback(self.close)
        self.pending = bytearray()
        self.session = None
        self.available = False
        self.call = 0
        self.sequences = set()
        self.send("start", dir=directory, bind=address, port=self.port, voice=True)
        ready = self.expect("ready", addr=f"{address}:{self.port}")
        self.id, self.invite = ready["id"], ready["invite"]
        voice.check("relay" not in ready and re.fullmatch(r"mm1\.[A-Za-z0-9_-]{72}", self.invite),
                    "invalid direct invite")
        raw = base64.urlsafe_b64decode(self.invite[4:])
        destination = ipaddress.IPv4Address(address).packed + self.port.to_bytes(2, "big")
        voice.check(raw[:32].hex() == self.id and raw[32:38] == destination,
                    "unexpected identity or destination")

    def close(self):
        # On failure give the remote helper EOF so the handset can remove its key.
        try:
            if self.process.poll() is None:
                self.process.stdin.close()
                self.process.wait(timeout=3)
        except (BrokenPipeError, subprocess.TimeoutExpired):
            pass
        finally:
            super().close()


def run():
    """Called by preview only after both Phosh seats pass their startup checks."""
    previous = signal.signal(signal.SIGALRM, voice.deadline)
    signal.alarm(90)
    phase = "startup"
    try:
        with ExitStack() as stack:
            a, b = (Guest(stack, name) for name in chat_check.GUESTS)
            voice.check(a.id != b.id, "duplicate identities")
            for caller, listener, tag in ((a, b, 1), (b, a, 6)):
                phase = "chat consent"
                voice.connect(caller, listener)
                for peer in (caller, listener):
                    peer.control("ready", fresh=True)
                phase = "call decline"
                voice.ring(caller, listener)
                voice.quiet(a, b)
                listener.voice("end")
                voice.ended(a, b)
                voice.chat(caller, listener, tag)

                phase = "answer"
                voice.ring(caller, listener)
                voice.answer(caller, listener)
                phase = "two-way media and chat"
                voice.media(caller, listener, tag + 1)
                for offset, muted in ((2, True), (3, False)):
                    phase = "mute" if muted else "resume"
                    caller.voice("mute", muted=muted)
                    caller.control("active", muted=muted)
                    voice.media(caller, listener, tag + offset, muted=muted)
                phase = "hangup"
                caller.voice("end")
                voice.ended(a, b)
                voice.chat(listener, caller, tag + 4)
                voice.disconnect(caller, listener)
            phase = "shutdown"
            a.stop()
            b.stop()
    except Exception:
        raise RuntimeError(f"Full desktop silent calls failed during {phase}") from None
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)
    print("Full desktop silent calls passed decline, two-way synthetic audio, mute, resume, "
          "chat receipts and clean shutdown.", flush=True)
