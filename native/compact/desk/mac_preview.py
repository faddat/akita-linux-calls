#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""One virtual Manjaro phone and a local Mac app. No physical USB or camera."""
import argparse
from contextlib import ExitStack, contextmanager
import json
import os
from pathlib import Path
import resource
import select
import signal
import stat
import subprocess
import sys
import tempfile
import termios
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from apps import host_chat
from compact import preview
from compact.desk import peer, upload, virtual


LIMIT = 8 << 20


def check(ok):
    if not ok:
        raise ValueError("Preview link unavailable")


class Monitor:
    """Private QMP pipes. The user can request a single virtual display frame."""

    def __init__(self, process):
        self.process = process
        self.stream = process.stdout.fileno()
        self.buffer = bytearray()
        check("QMP" in self.message(time.monotonic() + 20))
        self.request("qmp_capabilities")

    def message(self, until, image=None, pipe=None):
        while b"\n" not in self.buffer:
            left = until - time.monotonic()
            check(left > 0 and self.process.poll() is None)
            waiting = [self.stream] if pipe is None else [self.stream, pipe]
            ready, _, _ = select.select(waiting, [], [], left)
            check(ready)
            if pipe in ready:
                part = os.read(pipe, 64 << 10)
                check(part and len(image) + len(part) <= LIMIT)
                image.extend(part)
            if self.stream in ready:
                part = os.read(self.stream, 16384)
                check(part and len(self.buffer) + len(part) <= 65536)
                self.buffer.extend(part)
        line, _, self.buffer = self.buffer.partition(b"\n")
        message = json.loads(line)
        check(isinstance(message, dict))
        return message

    def request(self, command, *, image=None, pipe=None, **kwargs):
        wire = json.dumps({"execute": command, "arguments": kwargs}).encode("ascii") + b"\n"
        check(len(wire) < 512 and self.process.stdin.write(wire) == len(wire))
        self.process.stdin.flush()
        until = time.monotonic() + 12
        for _ in range(64):
            event = self.message(until, image, pipe)
            if "event" in event:
                continue
            check(event == {"return": {}})
            return
        raise ValueError

    def capture(self, work, *, ppm=False):
        # QEMU streams the frame to a named pipe in its private directory.
        # No regular image file, desktop capture or camera input is used.
        path = work / "frame.pipe"
        frame = bytearray()
        with ExitStack() as stack:
            os.mkfifo(path, 0o600)
            stack.callback(path.unlink)
            rd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
            stack.callback(os.close, rd)
            # Hold a writer open until QEMU has closed its copy so the
            # nonblocking read side never spins on a premature EOF.
            hold = os.open(path, os.O_WRONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
            stack.callback(os.close, hold)
            check(stat.S_ISFIFO(os.fstat(rd).st_mode) and os.path.samestat(os.fstat(rd), os.fstat(hold)))
            self.request("screendump", image=frame, pipe=rd, filename=path.name, format="ppm" if ppm else "png")
            while True:
                try:
                    part = os.read(rd, 64 << 10)
                except BlockingIOError:
                    break
                check(part and len(frame) + len(part) <= LIMIT)
                frame.extend(part)
        check(frame.startswith(b"P6\n" if ppm else b"\x89PNG\r\n\x1a\n") and len(frame) <= LIMIT)
        return frame


def reader_path(path):
    info = path.lstat()
    check(path.is_absolute() and path.resolve(strict=True) == path and info.st_uid == os.getuid()
          and info.st_nlink == 1 and info.st_mode == stat.S_IFREG | 0o700)


def decode(reader, frame, work):
    reader_path(reader)
    check(0 < len(frame) <= LIMIT)
    result = subprocess.run([reader], cwd=work, input=frame, stdout=subprocess.PIPE, timeout=15,
                            stderr=subprocess.DEVNULL, env={"PATH": os.defpath, "TMPDIR": str(work)})
    if result.returncode:
        return None
    peer.ticket(result.stdout)
    return result.stdout


@contextmanager
def running(folder, pack, digest, *, headless=False):
    preview.require_private(folder)
    check((pack is None) == (digest is None))
    with ExitStack() as stack:
        if pack is not None:
            source, size = stack.enter_context(upload.checked(pack, digest))
        work = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="mm-mac-"))).resolve()
        session, channel = stack.enter_context(peer.private_pair())
        if pack is None:
            args = virtual.compact_link(folder, channel.fileno(), headless=headless)
        else:
            ports = upload.ports_for(1)
            args = virtual.command(folder, ports=ports, peer_fd=channel.fileno(), headless=headless)
        args.extend(["-qmp", "stdio"])
        process = subprocess.Popen(args, cwd=work, pass_fds=(channel.fileno(),), bufsize=0,
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        stack.callback(process.stdout.close)
        stack.callback(process.stdin.close)
        stack.callback(preview.stop, [process])
        channel.close()
        monitor = Monitor(process)
        if pack is not None:
            deadline = time.monotonic() + (240 if preview.accelerator() == "tcg" else 55)
            upload.send_virtual(ports[0], source, size, digest, [process], deadline=deadline)
        check(process.poll() is None and not session.done.is_set())
        yield work, monitor, session


def display(procs, session, local):
    if session.done.is_set() or not host_chat._terminal() or not host_chat._alive(procs):
        return
    try:
        sys.stdout.write("\x1b[?1049h\x1b[2J\x1b[H")
        print("Copy only this temporary invite to Mobile Chat on this Mac.\n")
        print(local, flush=True)
        print("\nConnect on the Mac. Compare both full IDs before accepting on the virtual phone.\n"
              "Leave this terminal open during chat. Press Return here to discard the phone.", flush=True)
        host_chat._enter(procs, session.done)
    finally:
        sys.stdout.write("\x1b[2J\x1b[H\x1b[?1049l")
        sys.stdout.flush()


def prompt(work, monitor, session, reader):
    procs = [monitor.process]
    print("Choose and confirm an 8–12 digit PIN. Drag up and unlock.\n"
          "On the virtual phone open Mobile Chat, choose Local network, Start sharing and Show QR.\n"
          "On the Mac open Mobile Chat, select Local and Loopback (127.0.0.1), then Start sharing.\n"
          "Keep the invite private. Clipboard history can retain it.", flush=True)
    while not session.done.is_set() and host_chat._alive(procs) and host_chat._terminal():
        termios.tcflush(sys.stdin.fileno(), termios.TCIFLUSH)
        print("Press Return to read the current virtual phone screen once, or type q and Return to quit.",
              flush=True)
        if not host_chat._enter(procs, session.done) or session.done.is_set() or not host_chat._alive(procs):
            return
        frame = monitor.capture(work)
        try:
            raw = decode(reader, frame, work)
        finally:
            frame.clear()
        if session.done.is_set() or not host_chat._alive(procs) or not host_chat._terminal():
            return
        if raw is None:
            print("No readable local invite. Show the entire phone QR before trying again.", flush=True)
            continue
        display(procs, session, session.share(raw))
        return


def image_arguments(parser):
    parser.add_argument("boot", type=Path)
    parser.add_argument("pack", type=Path, nargs="?")
    parser.add_argument("sha256", nargs="?")
    parser.add_argument("--compact", action="store_true", help="Use the embedded apps with no pack or upload port")


def check_arguments(parser, args):
    if args.compact:
        if args.pack is not None or args.sha256 is not None:
            parser.error("Omit the pack and digest with --compact")
    elif args.pack is None or args.sha256 is None:
        parser.error("Supply a pack and digest or specify --compact")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    image_arguments(parser)
    parser.add_argument("reader", type=Path, help="Trusted private ReadInvite executable")
    args = parser.parse_args(argv)
    check_arguments(parser, args)
    if sys.platform != "darwin" or not host_chat._terminal():
        parser.error("Use a foreground Mac terminal on a trusted computer")

    def interrupt(*_):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, interrupt)
    os.umask(0o077)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    try:
        reader_path(args.reader)
        print("Booting one compact Manjaro phone." if args.compact else
              "Booting one virtual Manjaro phone with the desktop app pack.", flush=True)
        with running(args.boot, args.pack, args.sha256) as (work, monitor, session):
            if not args.compact:
                print("Apps mounted.", flush=True)
            prompt(work, monitor, session, args.reader)
    except KeyboardInterrupt:
        return 130
    except (ValueError, RuntimeError, OSError, subprocess.SubprocessError, termios.error):
        sys.exit("Preview closed. Check the private image, matching app pack and Mac QR reader.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
