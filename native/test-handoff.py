#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Boot an unsigned Akita or Komodo lab kernel and ramdisks on diskless QEMU virt."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import runpy
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import time

if __name__ == "__main__":
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(Path(__file__).resolve().parent))

BOOT = Path(__file__).resolve().parents[1] / "boot"
DTBS = {"akita": "zuma-akita.dtb", "komodo": "zumapro-komodo.dtb", "husky": "zuma-husky.dtb"}
EARLY, POST = 26371, 26372
RAMDISKS = ("vendor_boot/vendor_ramdisk00", "vendor_kernel_boot/vendor_ramdisk00", "init_boot/ramdisk")


def checked(work, argv, stage, stdout=subprocess.DEVNULL):
    result = subprocess.run(argv, cwd=work, stdin=subprocess.DEVNULL, stdout=stdout,
                            stderr=subprocess.DEVNULL, timeout=120,
                            env=dict(os.environ, TMPDIR=str(work), PYTHONDONTWRITEBYTECODE="1"))
    if result.returncode:
        raise ValueError(f"{stage} failed")


def pin_unpacker(source, work):
    lock = json.loads((BOOT / "toolchain.lock.json").read_text())
    digest = next(item["sha256"] for item in lock["files"]
                  if item["path"] == "system/tools/mkbootimg/unpack_bootimg.py")
    data = source.read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError("AOSP unpacker differs from boot/toolchain.lock.json")
    target = work / "unpack_bootimg.py"
    target.write_bytes(data)
    return target


def same_contents(first, second):
    # filecmp caches even deep comparisons by size and modification time.
    # Repacking within one filesystem clock tick must recheck all bytes.
    with first.open("rb") as left, second.open("rb") as right:
        while True:
            chunk = left.read(1 << 20)
            if chunk != right.read(1 << 20):
                return False
            if not chunk:
                return True


def assemble(work, board, device="akita"):
    # Only boot bytes extracted from the package. The board files are references.
    with (work / "Image").open("xb") as image:
        checked(work, ["lz4", "-dc", "boot/kernel"], "kernel decompression", stdout=image)
    for part, reference in (("Image", "Image"), ("vendor_kernel_boot/dtb", DTBS[device]),
                            (RAMDISKS[1], "initramfs.cpio.lz4")):
        if not same_contents(work / part, board / reference):
            raise ValueError(f"Package differs from board {reference}")
    with (work / "initrd").open("xb") as initrd:
        for part in RAMDISKS:
            with (work / part).open("rb") as source:
                shutil.copyfileobj(source, initrd)


def validate_package(work, board, package, unpacker, device, selector, reference):
    if device in ("komodo", "husky"):
        # The model-specific audit checks all five images against the selected reference,
        # board and raw selector. Its vendor arguments and DTB differ from Akita.
        checked(work, [sys.executable, BOOT.parent / device / "boot/lab.py", "check",
                       "--board", board, "--out", package, "--selector", selector.absolute(),
                       "--reference", reference], f"{device}/boot/lab.py check")
    else:
        checked(work, [sys.executable, BOOT / "compat/handoff.py", package], "boot/compat/handoff.py")
        checked(work, [sys.executable, BOOT / "validate.py", package, "--unpack-bootimg", unpacker],
                "boot/validate.py")


def prepare(work, board, package, source, *, device, selector, reference):
    from board_check import verify_board

    info = verify_board(board, device=device)
    if not stat.S_ISDIR(package.lstat().st_mode):
        raise ValueError("Expected a real package directory")
    for path in (package, *package.iterdir()):
        details = path.lstat()
        if (path != package and not stat.S_ISREG(details.st_mode)
                or details.st_uid != os.getuid() or details.st_mode & 0o077):
            raise ValueError("Expected an owner-private package directory with regular files")
    unpacker = pin_unpacker(source, work)
    validate_package(work, board, package, unpacker, device, selector, reference)
    for name in ("boot", "vendor_boot", "vendor_kernel_boot", "init_boot"):
        checked(work, [sys.executable, unpacker, "--boot_img", package / f"{name}.img", "--out", name],
                f"unpack {name}.img")
    if device in ("komodo", "husky"):
        # Only share the LZ4 framing and arm64 RAM kernel checks across profiles.
        compat = runpy.run_path(str(BOOT / "compat/handoff.py"))
        for part in ("boot/kernel", *RAMDISKS):
            compat["legacy"]((work / part).read_bytes(), part)
        compat["kernel_config"]((board / "Image").read_bytes())
    assemble(work, board, device)
    key_type, key = info["host_pub"].split()[:2]
    (work / "known_hosts").write_text(f"akita-handoff {key_type} {key}\n")
    (work / "client").symlink_to(board / "client")
    return info


def command(accel):
    return [
        "qemu-system-aarch64", "-machine", f"virt,accel={accel}", "-cpu", "max" if accel == "tcg" else "host",
        "-m", "4G", "-smp", "2", "-nodefaults", "-no-reboot", "-display", "none",
        "-monitor", "none", "-serial", "file:serial.log",
        "-kernel", "Image", "-initrd", "initrd",
        "-append", "console=null rdinit=/init akita.lab=virt akita.peer=1 net.ifnames=0 panic=0",
        "-netdev", "user,id=ctl,restrict=on,ipv6=off,"
        f"hostfwd=tcp:127.0.0.1:{EARLY}-:2222,hostfwd=tcp:127.0.0.1:{POST}-:2223",
        "-device", "virtio-net-pci,netdev=ctl,mac=52:54:00:ab:22:01,addr=01",
        # akita-access expects eth1. Its virtual hub has no other members.
        "-netdev", "hubport,id=lan,hubid=1",
        "-device", "virtio-net-pci,netdev=lan,mac=52:54:00:aa:77:01,addr=02",
        "-device", "virtio-rng-pci",
    ]


def ssh(work, port, remote, stdin=subprocess.DEVNULL, timeout=12):
    return subprocess.run([
        "ssh", "-F", "/dev/null", "-p", str(port), "-i", "./client",
        "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "IdentityAgent=none",
        "-o", "PreferredAuthentications=publickey", "-o", "HostKeyAlias=akita-handoff",
        "-o", "StrictHostKeyChecking=yes", "-o", "UpdateHostKeys=no",
        "-o", "GlobalKnownHostsFile=/dev/null", "-o", "UserKnownHostsFile=./known_hosts",
        "-o", "ClearAllForwardings=yes", "-o", "ConnectTimeout=4",
        "root@127.0.0.1", remote,
    ], cwd=work, stdin=stdin, capture_output=True, timeout=timeout)


def wait_ssh(vm, work, port, remote, limit):
    end = time.monotonic() + limit
    while time.monotonic() < end:
        if vm.poll() is not None:
            raise RuntimeError(f"QEMU exited before SSH on port {port}. Check accelerator and ports.")
        try:
            reply = ssh(work, port, remote)
            if reply.returncode != 255:
                return reply
        except subprocess.TimeoutExpired:
            pass
        time.sleep(0.5)
    raise TimeoutError(f"Timed out waiting for pinned SSH on port {port}")


GUEST = r"""
set -eu
grep -Eq '^ID="?manjaro-arm"?$' /etc/os-release
test "$(uname -m)" = aarch64
test "$(cat /proc/1/comm)" = systemd
systemctl is-active --quiet akita-access.service
test "$(findmnt -no FSTYPE --mountpoint /)" = overlay
test "$(findmnt -no FSTYPE --mountpoint /run/akita/lower)" = squashfs
routes=$(ip route show default && ip -6 route show default)
test -z "$routes"
test "$(cat /sys/class/net/eth1/address)" = 52:54:00:aa:77:01
tr ' ' '\n' </proc/cmdline | grep -Fxq 'console=null'
consoles=$(cat /proc/consoles)
test -z "$consoles"
uname -r
systemctl --version | head -n1
dmesg
"""


def check_boot(output, release, serial_bytes):
    # Reject partial or noisy runs. Never echo arbitrary guest data or the kernel log.
    kernel, _, rest = output.partition(b"\n")
    systemd, _, log = rest.partition(b"\n")
    version = re.match(rb"systemd ([0-9]+)\b", systemd)
    if kernel != release.encode() or not version:
        raise RuntimeError("Unexpected kernel or missing systemd version")
    if serial_bytes or b"unable to open an initial console" not in log:
        raise RuntimeError("Did not reproduce an unavailable initial console")
    freed = re.search(rb"Freeing initrd memory: (\d+)K", log)
    if not freed or re.search(rb"(initramfs|initrd|unpack|decompress).*(fail|err|invalid|corrupt)", log, re.I):
        raise RuntimeError("Missing initrd release or kernel unpack error")
    return f"Manjaro ARM, systemd {version[1].decode()}, {release}, initrd freed {freed[1].decode()} KiB"


def exercise(vm, work, board, info, limit):
    probe = wait_ssh(vm, work, EARLY, "uname", limit)
    if probe.returncode != 64:
        raise RuntimeError("Receiver did not reject a non-loader command")
    truncated = ssh(work, EARLY, "load-root")
    if truncated.returncode != 65 or b"wrong length" not in truncated.stderr:
        raise RuntimeError("Receiver did not reject the empty upload")
    print(f"Receiver rejected both probes. Streaming {info['root_size']} bytes.", flush=True)
    with (board / "root.sqfs").open("rb") as root:
        response = ssh(work, EARLY, "load-root", stdin=root, timeout=320)
    if response.returncode or response.stdout.strip() != b"AKITA_ROOT_VERIFIED":
        raise RuntimeError("Guest did not verify the board root")
    print("Root verified in guest RAM.", flush=True)
    result = wait_ssh(vm, work, POST, GUEST, limit)
    if result.returncode:
        raise RuntimeError("Manjaro, systemd, console or initrd check failed")
    print(check_boot(result.stdout, info["release"], (work / "serial.log").stat().st_size))
    print("No initial console, serial output or initrd unpack errors.")


def boot(work, board, info, accel):
    for port in (EARLY, POST):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", port))
    with subprocess.Popen(command(accel), cwd=work, stdin=subprocess.DEVNULL,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as vm:
        try:
            exercise(vm, work, board, info, 240 if accel == "tcg" else 75)
        finally:
            if vm.poll() is None:
                vm.terminate()
                try:
                    vm.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    vm.kill()
                    vm.wait()


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("board", type=Path)
    parser.add_argument("package", type=Path)
    parser.add_argument("--unpack-bootimg", type=Path, required=True)
    parser.add_argument("--device", choices=DTBS, default="akita")
    parser.add_argument("--selector", type=Path, help="Komodo or Husky, raw selector overlay (.dtbo)")
    parser.add_argument("--reference", help="Komodo or Husky, offline build reference from its lab manifest")
    parser.add_argument("--accel", choices=("hvf", "kvm", "tcg"), default=(
        "hvf" if sys.platform == "darwin" and platform.machine() == "arm64" else
        "kvm" if platform.machine() == "aarch64" and Path("/dev/kvm").exists() else "tcg"))
    args = parser.parse_args(argv)
    if args.device in ("komodo", "husky"):
        if args.selector is None or not args.reference:
            parser.error(f"--device {args.device} requires --selector and --reference")
    elif args.selector is not None or args.reference is not None:
        parser.error("--selector and --reference require --device komodo or husky")
    return args


def main():
    args = parse_args()
    os.umask(0o077)

    def terminate(_signum, _frame):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, terminate)
    board = args.board.absolute()
    with tempfile.TemporaryDirectory(prefix=f"{args.device}-handoff-") as tmp:
        work = Path(tmp)
        info = prepare(work, board, args.package.absolute(), args.unpack_bootimg,
                       device=args.device, selector=args.selector, reference=args.reference)
        print(f"Verified {args.device} board and package. Booting {work.joinpath('initrd').stat().st_size} initrd bytes "
              f"on QEMU virt ({args.accel}).", flush=True)
        boot(work, board, info, args.accel)
    print("Handoff passed on QEMU virt. Pixel bootloader and hardware untested.")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, RuntimeError, OSError, subprocess.SubprocessError) as exc:
        sys.exit(f"Handoff failed. {exc}")
