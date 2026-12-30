# SPDX-License-Identifier: GPL-2.0-only
"""Optional, single-direction Mobile Chat invite handoff for an interactive preview pair."""
from pathlib import Path
import select
import shlex
import sys

from . import invite_guest


def transfer(ssh):
    """Use the launcher's pinned guest SSH transport. Keep the invite on anonymous pipes."""
    try:
        from .chat_check import GUARD

        script = Path(invite_guest.__file__).read_text(encoding="utf-8")
        data = b""
        for number, name in enumerate(("one", "two"), 1):
            launch = shlex.join([
                "runuser", "-u", "handset", "--", "env", "XDG_RUNTIME_DIR=/run/user/1000",
                "DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus", "WAYLAND_DISPLAY=wayland-0",
                "LANG=C.UTF-8", "/usr/bin/python3", "-IB", "-c", script, str(number),
            ])
            command = (f"id={number}\nother={3 - number}\n" + GUARD
                       + "grep -Fqw akita.panel=portrait /proc/cmdline\n"
                       + "test -S /run/user/1000/wayland-0\ncd /home/handset\n" + launch + "\ncheck_lan")
            result = ssh(name, [command], input=data, timeout=12)
            if result.returncode:
                return False
            data = result.stdout
            if number == 1:
                invite_guest.endpoint(data.decode("ascii"), 1)
        return data == b"COPIED"
    except Exception:
        # Even a timeout can include the entire remote command or partial output.
        return False


def prompt(ssh, procs=()):
    if not sys.stdin.isatty():
        return
    print("Unlock both phones and open Mobile Chat on each. Leave Local network selected "
          "and tap Start sharing on both. Leave Friend’s invite empty on phone two.", flush=True)
    while True:
        print("Press Enter to copy phone one’s invite to phone two, or type s and Enter to skip. ",
              end="", flush=True)
        try:
            while procs and not select.select([sys.stdin], [], [], 0.25)[0]:
                if any(p.poll() is not None for p in procs):
                    return
            answer = sys.stdin.readline()
        except (OSError, ValueError):
            return
        if not answer or answer.strip().lower() in ("s", "skip"):
            return
        if any(p.poll() is not None for p in procs):
            return
        if answer != "\n":
            continue
        if transfer(ssh):
            print("Invite copied. Tap Connect on phone two when ready. Compare both full IDs "
                  "before accepting on phone one.", flush=True)
            return
        print("Could not confirm the copy. Check both sharing screens and the empty field, "
              "then retry or skip.", flush=True)
