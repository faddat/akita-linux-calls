#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Add Iroh Check to a volatile Phosh seat and wait for a synthetic USB call."""

import argparse
import asyncio
import base64
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import resource
import shlex
import subprocess
import sys
import tempfile
import wave

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parent / "client")]
from probe import usb  # noqa: E402
from touch import install, pair, responder  # noqa: E402
import voice  # noqa: E402

board = usb.board
AS_USER = ("runuser -u handset -- env XDG_RUNTIME_DIR=/run/user/1000 "
           "DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus "
           "WAYLAND_DISPLAY=wayland-0 LANG=C.UTF-8")
PYTHON = AS_USER + " /usr/bin/python3 -I -B "
LAUNCH = PYTHON + str(install.ROOT / "launch.py")
require = pair.require


def package(pcm):
    require(len(pcm) == usb.NBYTES)
    contents = {name: base64.b64encode(pcm if name == "synthetic.pcm" else (HERE / name).read_bytes())
                .decode("ascii") for name in install.FILES}
    data = json.dumps(contents, sort_keys=True).encode("ascii")
    install.parse(data)
    return data


def header(release):
    require(board.matches_release("akita", release) and re.fullmatch("[a-zA-Z0-9._+-]+", release))
    lines = [board.REPORT, 'test "$(id -u)" = 0', 'test "$(id -u handset)" = 1000',
             'test "$(uname -r)" = ' + shlex.quote(release),
             'test -d /run/akita/seat-started', 'systemctl -q is-active phosh.service',
             'test -S /run/user/1000/bus', 'test -S /run/user/1000/wayland-0',
             'ulimit -c 0']
    for app in (pair.BINARY, usb.PHONE_CODEC, "/usr/local/lib/akita/iroh/session.py"):
        lines += [f"test -f /run/akita/lower{app}", f"test -f {app}",
                  f"lower=$(sha256sum </run/akita/lower{app})", f"live=$(sha256sum <{app})",
                  'test -n "$lower"', 'test "$lower" = "$live"']
        if app == pair.BINARY:
            lines.append(f"test -x {app}")
        if app.endswith(".py"):
            digest = hashlib.sha256((HERE.parent / "client" / Path(app).name).read_bytes()).hexdigest()
            lines.append(f"echo '{digest}  {app}' | sha256sum -c --status -")
    return "\n".join(lines) + "\n"


def exchange(ssh, folder, info, body, payload):
    request = [*ssh[:-1], header(info["release"]) + body]
    out = subprocess.check_output(request, cwd=folder, input=payload,
                                  stderr=subprocess.DEVNULL, timeout=24)
    expected = f"AKITA_MANJARO {info['release']}\n".encode("ascii")
    require(out.startswith(expected))
    return out[len(expected):]


def provision(ssh, folder, info, pcm, source, public):
    setup = json.dumps({"peer": pair.identity(public), "host": pair.address(source)}).encode("ascii")
    data = package(pcm)
    digest = hashlib.sha256(data).hexdigest()
    program = (HERE / "install.py").read_text(encoding="utf8")
    copy = "exec /usr/bin/python3 -I -B -c " + shlex.quote(program) + " " + digest
    require(exchange(ssh, folder, info, copy, data) == b"")
    result = exchange(ssh, folder, info, LAUNCH + " --pair\nexec " + LAUNCH + " --check", setup)
    remote, marker, rest = result.decode("ascii").split("\n")
    require(remote != public and marker == "AKITA_IROH_CHECK_READY" and not rest)
    return pair.identity(remote)


def run(args):
    require(sys.platform == "darwin" and os.geteuid() != 0)
    require(args.helper.is_absolute() and args.helper.is_file() and os.access(args.helper, os.X_OK))
    require(1 <= args.minutes <= 60)
    voice._opus()
    a, b = [usb.private_sample(args.samples / f"{name}-synthetic.wav", i)
            for i, name in enumerate(("alice", "bob"))]
    folder = args.board.resolve(strict=True)
    info = board.verify_board(folder, device="akita")
    source = usb.link(args.interface)

    def validate():
        require(usb.link(args.interface) == source)

    pub = " ".join(info["host_pub"].split()[:2])
    require(re.fullmatch("ssh-ed25519 [a-zA-Z0-9+/]+=*", pub))
    # One foreground responder per private board bundle. Never write to it.
    with (folder / "client").open("rb") as lock, tempfile.TemporaryDirectory(prefix="iroh-check-") as temp:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        hosts = Path(temp) / "known_hosts"
        hosts.write_text(f"{board.ALIAS} {pub}\n", encoding="ascii")
        ssh = board.ssh_args(hosts, False, source=source)
        key = Path(temp) / "identity"
        public = pair.keygen(args.helper, key)
        validate()
        remote = provision(ssh, folder, info, a, source, public)
        argv = pair.command(args.helper, key, remote, source, phone=False)
        validate()
        print(f"Synthetic speech only. No microphone or playback. Waiting up to {args.minutes} minutes.")
        print("Leave this window open. Press Control-C to stop.")
        asyncio.run(responder.serve(argv, b, args.minutes * 60, validate))


def main():
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("board", type=Path)
    cli.add_argument("--interface", required=True)
    cli.add_argument("--helper", required=True, type=Path)
    cli.add_argument("--samples", required=True, type=Path)
    cli.add_argument("--minutes", default=15, type=int)
    args = cli.parse_args()
    os.umask(0o077)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    try:
        run(args)
    except KeyboardInterrupt:
        print("USB responder closed.")
    except BlockingIOError:
        raise SystemExit("Another responder is open. Use its window.") from None
    except (OSError, RuntimeError, ValueError, TypeError, KeyError, subprocess.SubprocessError, wave.Error):
        raise SystemExit("Stopped. Close Iroh Check on the phone and verify the lab, samples and USB link.") from None


if __name__ == "__main__":
    main()
