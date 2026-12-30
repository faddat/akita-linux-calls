# SPDX-License-Identifier: GPL-2.0-only
"""Let a local Mac chat client reach one consenting virtual phone over its pinned SSH link."""
import base64
from contextlib import contextmanager
import os
from pathlib import Path
import select
import shlex
import socket
import subprocess
import sys
import threading
import time

from . import host_chat_guest as guest
from . import invite_guest


def _command(code, *args):
    from .chat_check import GUARD

    return ("id=1\nother=2\n" + GUARD
            + "grep -Fqw akita.panel=portrait /proc/cmdline\n"
            + "ip -4 route get 10.77.0.1 | grep -Fq 'local 10.77.0.1 dev lo '\n"
            + "test -S /run/user/1000/wayland-0\ncd /home/handset\n"
            + shlex.join(["runuser", "-u", "handset", "--", "env", "XDG_RUNTIME_DIR=/run/user/1000",
                          "DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus", "WAYLAND_DISPLAY=wayland-0",
                          "LANG=C.UTF-8", "/usr/bin/python3", "-IB", "-c", code, *args]))


def _local_invite(invite, port):
    invite_guest.endpoint(invite, 1)
    if not 1024 <= port <= 65535:
        raise ValueError
    raw = base64.urlsafe_b64decode(invite[4:])
    route = socket.inet_aton(guest.LOCAL) + port.to_bytes(2, "big")
    return "mm1." + base64.urlsafe_b64encode(raw[:32] + route + raw[38:]).decode("ascii")


def _open(ssh):
    view = Path(invite_guest.__file__).read_text(encoding="utf-8")
    result = ssh("one", [_command(view, "1")], input=b"", timeout=12)
    if result.returncode:
        raise ValueError
    invite = result.stdout.decode("ascii")
    invite_guest.endpoint(invite, 1)
    # The second SSH session needs full-duplex, unbuffered pipes. Bundle both
    # trusted source files in memory. No user input or invite is in the command.
    code = ("import types\nview = types.ModuleType('preview_view')\n"
            + f"exec({view!r}, view.__dict__)\n"
            + Path(guest.__file__).read_text(encoding="utf-8")
            + "\ntry:\n    serve(view)\nexcept Exception:\n    raise SystemExit(1) from None\n")
    process = subprocess.Popen(
        ["ssh", "-F", "ssh_config", "-T", "akita-one", _command(code)],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0,
    )
    return invite, process


def _confirm(process, invite):
    # Refuse a changed app session or any startup banner. The guest emits this
    # only after checking the exact child, UDP socket and GTK invite again.
    deadline = time.monotonic() + 12
    pending = invite.encode("ascii")
    stream = process.stdout.fileno()
    while pending:
        left = deadline - time.monotonic()
        if left <= 0 or not select.select([stream], [], [], left)[0]:
            raise TimeoutError
        chunk = os.read(stream, len(pending))
        if not chunk or not pending.startswith(chunk):
            raise ValueError
        pending = pending[len(chunk):]


def _close(process):
    process.stdin.close()
    process.stdout.close()
    try:
        process.wait(timeout=2)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


def _alive(procs):
    return all(p.poll() is None for p in procs)


@contextmanager
def session(ssh, procs=(), *, _done=None):
    """Yield a private loopback invite for one running preview. Never print or save it."""
    done = _done if _done is not None else threading.Event()
    process = udp = thread = None
    try:
        try:
            if (len(procs) > 1 or not _alive(procs) or os.path.lexists("calls.sock")
                    or os.path.lexists("two/qmp.sock")):
                raise ValueError
            invite, process = _open(ssh)
            _confirm(process, invite)
            udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            udp.bind((guest.LOCAL, 0))
            address, port = udp.getsockname()
            if address != guest.LOCAL or not _alive(procs) or process.poll() is not None:
                raise ValueError
            private = _local_invite(invite, port)

            def active():
                return not done.is_set() and _alive(procs) and process.poll() is None

            def transport():
                try:
                    guest._pump(udp, process.stdout.fileno(), process.stdin.fileno(), active, handset=False)
                except Exception:
                    # Pipe closure, guest shutdown or invalid framing ends the link.
                    pass
                finally:
                    # End the guest worker even if a test client is still inside the context.
                    try:
                        udp.close()
                        process.stdin.close()
                    finally:
                        done.set()

            thread = threading.Thread(target=transport, daemon=True)
            thread.start()
        except Exception:
            raise RuntimeError("Could not verify the active virtual phone chat session") from None
        yield private
    finally:
        done.set()
        if thread is not None and thread.ident is not None:
            thread.join(timeout=2)
        if udp is not None:
            udp.close()
        if process is not None:
            _close(process)


def _terminal():
    try:
        return (sys.stdin.isatty() and sys.stdout.isatty()
                and os.ttyname(sys.stdin.fileno()) == os.ttyname(sys.stdout.fileno())
                and os.tcgetpgrp(sys.stdin.fileno()) == os.getpgrp())
    except (AttributeError, OSError, ValueError):
        return False


def _enter(procs, done=None):
    while _alive(procs) and (done is None or not done.is_set()):
        if select.select([sys.stdin], [], [], 0.25)[0]:
            return sys.stdin.readline() == "\n" and _terminal()
    return False


def prompt(ssh, procs):
    """Only a deliberate Enter on the foreground terminal can reveal a private invite."""
    if len(procs) != 1 or not _terminal():
        return
    print("Unlock the virtual phone. Open Mobile Chat, leave Local network selected and tap Start sharing.\n"
          "On the Mac, choose Local and Loopback, then Start sharing.", flush=True)
    while _alive(procs):
        print("Press Enter to show a private Mac invite on this terminal, or type s and Enter to skip. ",
              end="", flush=True)
        if not _enter(procs):
            return
        done = threading.Event()
        try:
            with session(ssh, procs, _done=done) as private:
                if not _terminal() or done.is_set():
                    return
                # Keep the invite on the alternate terminal screen, out of scrollback.
                try:
                    sys.stdout.write("\x1b[?1049h\x1b[2J\x1b[H")
                    print("Paste this private invite into Mobile Chat on this Mac only.\n")
                    print(private, flush=True)
                    print("\nChoose Connect on the Mac. Compare both full IDs before accepting on the phone.\n"
                          "Press Enter here to close the link and keep the phone running.", flush=True)
                    _enter(procs, done)
                finally:
                    sys.stdout.write("\x1b[2J\x1b[H\x1b[?1049l")
                    sys.stdout.flush()
            print("Private Mac link closed.", flush=True)
            return
        except (RuntimeError, OSError, ValueError, subprocess.SubprocessError):
            print("Check that the phone is sharing on the local network, then retry or skip.", flush=True)
