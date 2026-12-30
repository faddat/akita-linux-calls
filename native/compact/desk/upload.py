#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Send one pinned app pack to a virtual boot or an explicitly selected Akita USB boot."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
import hashlib
import os
from pathlib import Path
import re
import resource
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from compact import preview
from compact.desk import mac, transfer, virtual


@contextmanager
def checked(path, digest):
    if (not path.is_absolute() or path.resolve(strict=True) != path or not path.is_file()
            or not re.fullmatch("[0-9a-f]{64}", digest)):
        raise ValueError("Expected an absolute app pack and its trusted SHA-256")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as src:
        info = os.fstat(fd)
        if (info.st_uid != os.getuid() or info.st_nlink != 1 or info.st_mode != stat.S_IFREG | 0o600
                or not transfer.MIN_SIZE <= info.st_size <= transfer.MAX_SIZE or src.read(4) != b"hsqs"):
            raise ValueError("Use a private, unlinked 0600 app pack owned by you")
        src.seek(0)
        if hashlib.file_digest(src, "sha256").hexdigest() != digest:
            raise ValueError("App pack digest mismatch")
        src.seek(0)
        yield src, info.st_size


def ports_for(count):
    with ExitStack() as stack:
        ports = []
        for _ in range(count):
            sock = stack.enter_context(socket.socket(socket.AF_INET, socket.SOCK_STREAM))
            sock.bind(("127.0.0.1", 0))
            ports.append(sock.getsockname()[1])
        return tuple(ports)


def send_virtual(port, source, size, digest, children, *, deadline):
    # The restricted QEMU forward exists before the guest's listener. A
    # connection can be reset until PID 1 has started the app service.
    while time.monotonic() < deadline and all(p.poll() is None for p in children):
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=1) as sock:
                sock.setblocking(True)
                if any(p.poll() is not None for p in children) or time.monotonic() >= deadline:
                    break
                transfer.send(sock, source, size, digest, timeout=195)
                return
        except (OSError, transfer.TransferError):
            time.sleep(.25)
    raise RuntimeError("No app pack receipt from the virtual phone")


def show(folder, path, digest, *, pair=False, headless=False):
    preview.require_private(folder)
    count = 2 if pair else 1
    children = []
    with ExitStack() as stack:
        files = [stack.enter_context(checked(path, digest)) for _ in range(count)]
        work = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="mm-apps-"))).resolve()
        ports = ports_for(count)
        stack.callback(preview.stop, children)
        for i in range(1, count + 1):
            args = virtual.command(folder, i, ports=ports, pair=pair, headless=headless)
            child = subprocess.Popen(args, cwd=work, stdin=subprocess.DEVNULL,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            children.append(child)
            if i == 1 and pair:
                preview.wait_for_link(work, child)
        print("Waiting for the optional app layer on the private virtual network.", flush=True)
        deadline = time.monotonic() + (240 if preview.accelerator() == "tcg" else 55)
        with ThreadPoolExecutor(max_workers=count) as pool:
            pending = [pool.submit(send_virtual, port, *src, digest, children, deadline=deadline)
                       for port, src in zip(ports, files)]
            try:
                for n, task in enumerate(pending, 1):
                    task.result()
                    print(f"Phone {n} verified and mounted the app pack.", flush=True)
            except BaseException:
                preview.stop(children)
                raise
        if headless:
            return
        print("Choose a fresh 8–12 digit PIN on each keypad and confirm it. Swipe up and unlock.", flush=True)
        print("The app pack, PIN and messages disappear on shutdown. Close one window to finish.", flush=True)
        while all(p.poll() is None for p in children):
            time.sleep(.25)
        if any(p.poll() not in (0, None) for p in children):
            raise RuntimeError("Virtual phone stopped unexpectedly")


def usb(path, digest, interface):
    with checked(path, digest) as (src, size):
        print("Waiting for the Akita RAM lab USB network. Keep the cable attached.", flush=True)
        with mac.connect(interface) as sock:
            transfer.send(sock, src, size, digest, timeout=195)
    print("The receiver acknowledged the app layer. Use the temporary PIN screen on the phone.", flush=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--preview", metavar="BOOT", type=Path, help="Private compact virtual boot directory")
    modes.add_argument("--usb", action="store_true", help="Explicitly use an already booting Akita on macOS")
    parser.add_argument("--interface", metavar="enN", action="append",
                        help="Optional Mac USB interface for --usb")
    parser.add_argument("--pair", action="store_true", help="Run two virtual phones")
    parser.add_argument("--headless", action="store_true", help="Stop the preview after the mount receipt")
    parser.add_argument("pack", type=Path)
    parser.add_argument("sha256")
    args = parser.parse_args(argv)
    if args.usb and (args.pair or args.headless):
        parser.error("Select --preview to use --pair or --headless")
    if args.interface is not None and not args.usb:
        parser.error("--interface requires --usb")
    if args.interface and len(args.interface) != 1:
        parser.error("Supply just one --interface")
    if args.preview and not args.headless and not sys.stdin.isatty():
        parser.error("Use a terminal for the interactive preview or add --headless")

    def stop(*_):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, stop)
    os.umask(0o077)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    try:
        if args.usb:
            usb(args.pack, args.sha256, args.interface[0] if args.interface else None)
        else:
            show(args.preview, args.pack, args.sha256, pair=args.pair, headless=args.headless)
    except KeyboardInterrupt:
        return 130
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        sys.exit("No complete confirmation. Check the paired image, trusted pack, private link and startup window.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
