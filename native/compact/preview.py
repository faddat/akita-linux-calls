#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Run one or two disposable Manjaro Mobile phones from a compact QEMU bundle."""

import argparse
import os
from pathlib import Path
import platform
import signal
import stat
import subprocess
import sys
import tempfile
import time


SOCKET = "link.sock"
INPUTS = ("Image", "initramfs.cpio.lz4")


def require_private(folder):
    if not folder.is_absolute() or ".." in folder.parts:
        raise ValueError("Use an absolute path to a private preview folder")
    if folder.resolve(strict=True) != folder:
        raise ValueError("Use the real folder path without symbolic links")
    info = folder.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) != 0o700):
        raise ValueError("The preview folder must belong to you and have mode 0700")
    for name in INPUTS:
        info = (folder / name).lstat()
        if (not stat.S_ISREG(info.st_mode) or not info.st_size or info.st_uid != os.getuid()
                or info.st_mode & 0o077 or not info.st_mode & stat.S_IRUSR):
            raise ValueError(f"Expected a nonempty private regular file owned by you for {name}")


def accelerator():
    if platform.machine().lower() in ("arm64", "aarch64"):
        if sys.platform == "darwin":
            return "hvf"
        if sys.platform == "linux" and os.access("/dev/kvm", os.R_OK | os.W_OK):
            return "kvm"
    return "tcg"


def command(folder, peer=1, *, pair=False, headless=False, accel=None):
    """Build argv only. Both peers use the same private cwd for their Unix socket."""
    folder = Path(folder)
    if not folder.is_absolute() or peer not in ((1, 2) if pair else (1,)):
        raise ValueError("Choose a valid phone number and absolute folder path")
    if accel is None:
        accel = accelerator()
    if accel not in ("hvf", "kvm", "tcg"):
        raise ValueError("Unknown QEMU accelerator")
    display = "cocoa" if sys.platform == "darwin" else "gtk"
    argv = [
        "qemu-system-aarch64", "-no-user-config", "-nodefaults", "-no-reboot",
        "-machine", f"virt,accel={accel}", "-cpu", "max" if accel == "tcg" else "host",
        "-smp", "2", "-m", "1600M", "-name", f"Manjaro Mobile {peer}",
        "-display", "none" if headless else f"{display},zoom-to-fit=on",
        "-serial", "none", "-monitor", "none",
        "-kernel", str(folder / INPUTS[0]), "-initrd", str(folder / INPUTS[1]),
        "-append", f"console=null rdinit=/init akita.lab=virt akita.panel=portrait "
                   f"akita.peer={peer} net.ifnames=0 panic=0",
        "-object", "rng-builtin,id=rng0", "-device", "virtio-rng-pci,rng=rng0",
        "-device", "virtio-gpu-pci,xres=1080,yres=2400,edid=off",
        # Cocoa and ordinary GTK clicks produce pointer events. The compact
        # virtual image has a dedicated pointer-capable first-boot keypad.
        "-device", "virtio-tablet-pci", "-device", "virtio-keyboard-pci",
    ]
    if not pair:
        return argv + ["-nic", "none"]
    server = "on" if peer == 1 else "off"
    return argv + [
        "-netdev", f"stream,id=lan,addr.type=unix,addr.path={SOCKET},server={server}",
        "-device", f"virtio-net-pci,netdev=lan,mac=52:54:00:aa:77:0{peer}",
    ]


def wait_for_link(work, proc):
    deadline = time.monotonic() + 15
    while True:
        if proc.poll() is not None:
            raise RuntimeError("Phone 1 stopped before the private link was ready")
        try:
            info = (work / SOCKET).lstat()
        except FileNotFoundError:
            if time.monotonic() >= deadline:
                raise TimeoutError("Timed out waiting for the private phone link") from None
            time.sleep(0.1)
        else:
            if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.getuid():
                raise RuntimeError("Unexpected file in place of the private socket")
            return


def stop(children):
    for child in children:
        if child.poll() is None:
            child.terminate()
    for child in children:
        try:
            child.wait(timeout=5)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()


def preview(folder, *, pair=False, headless=False):
    require_private(folder)
    children = []
    with tempfile.TemporaryDirectory(prefix="mm-compact-") as tmp:
        work = Path(tmp).resolve()
        try:
            for peer in ((1, 2) if pair else (1,)):
                argv = command(folder, peer, pair=pair, headless=headless)
                child = subprocess.Popen(argv, cwd=work, stdin=subprocess.DEVNULL,
                                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                children.append(child)
                if pair and peer == 1:
                    wait_for_link(work, child)
            if headless:
                print("Headless preview running. Press Ctrl+C to stop.", flush=True)
            else:
                print("Choose and confirm an 8–12 digit PIN on each phone. Use a new code for this preview.", flush=True)
                print("Finish within three minutes. After a minute without input, close and reopen to start over.", flush=True)
                print("Swipe up on the lock screen and enter the same temporary PIN.", flush=True)
                if pair:
                    print("Open Mobile Chat on both, choose Local network and Start sharing.", flush=True)
                    print("Tap Exchange preview invites on both, then Connect on one.", flush=True)
                    print("Compare both IDs and tap Accept on the other phone.", flush=True)
                else:
                    print("This single-phone preview runs offline. Use --pair to try messaging.", flush=True)
                print("Close a window or press Ctrl+C to discard the preview.", flush=True)
            while all(child.poll() is None for child in children):
                time.sleep(0.25)
            if any(child.poll() not in (0, None) for child in children):
                raise RuntimeError("QEMU failed. Check the QEMU installation and preview inputs.")
        finally:
            stop(children)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("folder", type=Path, help="Absolute path to a private folder with Image and initramfs.cpio.lz4")
    parser.add_argument("--pair", action="store_true", help="Connect two phones with an isolated virtual link")
    parser.add_argument("--headless", action="store_true", help="Run without windows or interaction until stopped")
    args = parser.parse_args(argv)

    def terminate(_signum, _frame):
        raise KeyboardInterrupt

    previous = signal.signal(signal.SIGTERM, terminate)
    mask = os.umask(0o077)
    try:
        preview(args.folder, pair=args.pair, headless=args.headless)
    except KeyboardInterrupt:
        return 130
    except (OSError, RuntimeError, ValueError) as exc:
        raise SystemExit(f"Preview stopped. {exc}") from None
    finally:
        os.umask(mask)
        signal.signal(signal.SIGTERM, previous)
    return 0


if __name__ == "__main__":
    sys.exit(main())
