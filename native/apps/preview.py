#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Preview one or two PIN-locked Manjaro phones in disposable portrait QEMU guests."""
import argparse
from contextlib import ExitStack
import errno
import os
from pathlib import Path
import platform
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import lab
import seat


VIRTUAL = """set -eu
test "$(cat /run/akita/transport)" = 'virt eth0 10.0.2.15'
grep -qw akita.lab=virt /proc/cmdline
"""
CHECK = VIRTUAL + """systemctl is-active --quiet phosh.service
test -S /run/user/1000/wayland-0
grep -qx 'mode = 1080x2400' /etc/phosh/phoc.ini
grep -qx 'scale = 3' /etc/phosh/phoc.ini
runuser -u handset -- env XDG_RUNTIME_DIR=/run/user/1000 DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus \
    systemctl --user is-active --quiet sm.puri.Phosh.service
"""
POWER_OFF = VIRTUAL + "systemctl --no-block poweroff"


def stage(source, work, pair):
    """Use only the bundle's build inputs. Never reuse sockets, logs or SSH config."""
    for name in lab.NAMES:
        (work / name).mkdir(mode=0o700)
    files = [Path("client")]
    for name in lab.NAMES:
        files.extend(Path(name, f) for f in ("host.pub", "initramfs.cpio.lz4"))
    bases = [Path(".")]
    if pair and lab.guest_dir(source, "two") != source:
        bases.append(Path("two"))
        files.extend([Path("two/client"), Path("two/client.pub")])
    for base in bases:
        # Only QEMU's read-only -kernel input and the SSH upload source may share inodes.
        for filename in ("Image", "root.sqfs"):
            path = base / filename
            try:
                os.link(source / path, work / path, follow_symlinks=False)
            except OSError as exc:
                if exc.errno not in (errno.EXDEV, errno.EPERM, errno.EACCES, errno.EOPNOTSUPP,
                                     errno.EMLINK, errno.EROFS, errno.ENOSYS):
                    raise
                files.append(path)
    for path in files:
        with (source / path).open("rb") as src, (work / path).open("xb") as dst:
            shutil.copyfileobj(src, dst, length=1024 * 1024)
    lab.require_private(work)
    lab.ssh_config(work)


def command(i, args):
    argv = lab.command(i, args.accel, portrait=True, windows=not args.headless)
    # QEMU's default 270 x 600 mm EDID makes Squeekboard shrink a
    # 1080 x 2400 phone keyboard to 51 logical pixels. Unknown dimensions
    # let it use its full-width fallback. Keep the explicit virtual mode.
    panel = argv.index("virtio-gpu-pci,xres=1080,yres=2400")
    argv[panel] += ",edid=off"
    if not args.pair:
        # lab.load checks eth1. Give it an isolated hub with no other ports.
        lan = "stream,id=lan,addr.type=unix,addr.path=calls.sock,server=on"
        argv[argv.index(lan)] = "hubport,id=lan,hubid=7"
    return argv + ["-audiodev", "none,id=quiet", "-device", "virtio-sound-pci,audiodev=quiet"]


def start(name, headless):
    if headless:
        pin = f"{secrets.randbelow(10**10):010d}\n".encode("ascii")
    else:
        print(f"Choose a temporary PIN for phone {name}.", flush=True)
        pin = seat.prompt()
    result = lab.ssh(name, [seat.VIRTUAL], input=pin, timeout=100)
    del pin
    if not headless:
        seat.check_started(result)
        return
    if result.returncode or result.stdout.strip() != b"AKITA_PHOSH_STARTED":
        raise RuntimeError(f"Phone {name} did not acknowledge Phosh startup")
    if lab.ssh(name, [CHECK], input=b"", timeout=20).returncode:
        raise RuntimeError(f"Phone {name} failed the portrait Phosh check")
    print(f"Phone {name} passed the Phosh check at 1080x2400 and 3x scale.", flush=True)


def power_off(name, proc):
    result = lab.ssh(name, [POWER_OFF], input=b"", timeout=15)
    # The guest can stop sshd before the channel returns an exit status.
    if result.returncode not in (0, 255) or proc.wait(timeout=90) != 0:
        raise RuntimeError(f"Phone {name} failed to power off")
    if result.returncode == 255 and b"Power down" not in Path(name, "console.log").read_bytes():
        raise RuntimeError(f"Phone {name} disconnected without confirming shutdown")
    print(f"Phone {name} powered off.", flush=True)


def run(args):
    names = lab.NAMES if args.pair else lab.NAMES[:1]
    procs = []
    if args.silent_calls:
        from apps import silent
        bundle = silent.prepare(*args.silent_calls)
    try:
        for i, name in enumerate(names, 1):
            with Path(name, "qemu.log").open("xb") as log:
                procs.append(subprocess.Popen(command(i, args), stdin=subprocess.DEVNULL,
                                              stdout=log, stderr=subprocess.STDOUT))
            if i == 1 and args.pair:
                lab.wait_until(Path("calls.sock").is_socket, procs, 15, "private virtual LAN")
        for name in names:
            try:
                lab.load(name, procs, 240 if args.accel == "tcg" else 75)
            except (TimeoutError, RuntimeError):
                # The loader can include raw SSH output in its exceptions.
                raise RuntimeError(f"Phone {name} failed the private loader or Manjaro checks") from None
        if args.silent_calls:
            for name in names:
                silent.install(lab.ssh, name, bundle)
            del bundle
        for name in names:
            start(name, args.headless)
        if args.headless:
            with ExitStack() as shutdown:
                for name, proc in zip(names, procs):
                    shutdown.callback(power_off, name, proc)
                if args.check_chat:
                    from apps import chat_check
                    chat_check.run()
                if args.silent_calls:
                    from apps import silent_check
                    silent_check.run()
        else:
            if args.silent_calls:
                print("Open Call Preview on both desktops. Calls use test frames with no microphone or sound.",
                      flush=True)
            print("Close a QEMU window or press Ctrl+C here to discard the preview.", flush=True)
            if args.copy_invite:
                from apps import copy_invite
                copy_invite.prompt(lab.ssh, procs)
            if args.host_chat:
                from apps import host_chat
                host_chat.prompt(lab.ssh, procs)
            while all(p.poll() is None for p in procs):
                time.sleep(0.25)
            if any(p.poll() not in (None, 0) for p in procs):
                raise RuntimeError("QEMU exited with an error")
    finally:
        for proc in procs:
            if proc.poll() is None:
                proc.terminate()
        for proc in procs:
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


def workspace(source):
    # Prefer the same filesystem for large read-only inputs. A bundle on a
    # read-only volume can still be previewed with a private temporary copy.
    prefix = ".akita-preview-"
    try:
        return tempfile.TemporaryDirectory(prefix=prefix, dir=source.parent)
    except OSError as exc:
        if exc.errno not in (errno.EROFS, errno.EACCES, errno.EPERM):
            raise
        parent = Path(tempfile.gettempdir()).resolve()
        if parent == source or source in parent.parents:
            raise ValueError("Temporary directory must be outside the lab bundle") from None
        return tempfile.TemporaryDirectory(prefix=prefix, dir=parent)


def preview(args):
    source = args.folder.expanduser()
    if source.is_symlink():
        raise ValueError("Refusing a linked lab folder")
    source = source.resolve(strict=True)
    lab.require_private(source)
    if not args.headless and not sys.stdin.isatty():
        raise ValueError("Use an interactive terminal for the temporary PIN or select --headless")
    previous = Path.cwd()
    with workspace(source) as tmp:
        work = Path(tmp)
        stage(source, work, args.pair)
        os.chdir(work)
        try:
            run(args)
        finally:
            os.chdir(previous)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("folder", type=Path, help="Private lab bundle")
    parser.add_argument("--pair", action="store_true", help="Connect two phones with a private virtual LAN")
    parser.add_argument("--headless", action="store_true", help="Check Manjaro and Phosh, then power off")
    parser.add_argument("--check-chat", action="store_true",
                        help="Test direct Mobile Chat on the private LAN with --pair --headless")
    parser.add_argument("--copy-invite", action="store_true",
                        help="Offer to fill phone two’s empty Mobile Chat invite field in an interactive --pair")
    parser.add_argument("--host-chat", action="store_true",
                        help="Offer a private loopback invite for one virtual phone and a local Mac client")
    parser.add_argument("--silent-calls", nargs=2, metavar=("ARM64_HELPER", "SHA256"),
                        help="Add Call Preview to a temporary pair. With --headless, test calls and chat")
    parser.add_argument("--accel", choices=("hvf", "kvm", "tcg"), default=(
        "hvf" if sys.platform == "darwin" and platform.machine() == "arm64" else
        "kvm" if platform.machine() == "aarch64" and Path("/dev/kvm").exists() else "tcg"))
    args = parser.parse_args(argv)
    if args.silent_calls and (not args.pair or args.copy_invite or args.host_chat or args.check_chat):
        parser.error("--silent-calls requires --pair without --copy-invite, --host-chat or --check-chat")
    if args.check_chat and not (args.pair and args.headless):
        parser.error("--check-chat requires --pair --headless")
    if args.copy_invite and (not args.pair or args.headless):
        parser.error("--copy-invite requires --pair without --headless")
    if args.host_chat and (args.pair or args.headless):
        parser.error("--host-chat requires a single interactive phone")

    def terminate(_signum, _frame):
        raise KeyboardInterrupt

    old_handler = signal.signal(signal.SIGTERM, terminate)
    old_mask = os.umask(0o077)
    try:
        preview(args)
    except KeyboardInterrupt:
        return 130
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        raise SystemExit(f"Preview stopped. {exc}") from None
    finally:
        os.umask(old_mask)
        signal.signal(signal.SIGTERM, old_handler)
    return 0


if __name__ == "__main__":
    sys.exit(main())
