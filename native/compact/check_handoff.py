#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Check the verified Akita candidate's expected wrong-board stop on diskless QEMU virt."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import select
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from compact import preview, verify  # noqa: E402


UNPACK = "system/tools/mkbootimg/unpack_bootimg.py"
PARTS = ("boot", "init_boot", "vendor_boot", "vendor_kernel_boot")
STEPS = (b"akita-compact: EMBEDDED_VERIFIED", b"akita-compact: SWITCH_ROOT",
         b"systemd 255", b"akita-compact: STOP GUARDS")
CONSOLE = "console=ttyAMA0 loglevel=4 systemd.log_target=console systemd.show_status=error"


def check(ok):
    if not ok:
        raise ValueError


class Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, "Invalid arguments. See --help.\n")


def owned(path, *, directory=False, public=False):
    info = path.lstat()
    check(path.is_absolute() and path.resolve(strict=True) == path and info.st_uid == os.getuid())
    check(not info.st_mode & (0o022 if public else 0o077))
    check(stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode) and info.st_size)
    return info


def prepare(args, work, env):
    root = args.candidate
    board, owner = root / "boot", root / "owner"
    for folder in (root, owner, root / "unsigned"):
        owned(folder, directory=True)
    preview.require_private(board)
    owned(board / "zuma-akita.dtb")
    owned(args.factory, public=True)
    owned(args.tools, directory=True, public=True)
    for script in (UNPACK, "system/external/avb/avbtool.py"):
        owned(args.tools / script, public=True)
    index = owner / "MANIFEST.json"
    before = owned(index)
    check(before.st_size <= 1 << 20)
    subprocess.run([sys.executable, "-IB", verify.BOOT / "owner/prepare.py", "verify",
                    "--unsigned", root / "unsigned", "--tools", args.tools, "--factory", args.factory],
                   env=env, cwd=work, check=True, timeout=600, stdin=subprocess.DEVNULL,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    # Bind the private copies used by the unpacker to the just-verified index.
    # The fifth image (dtbo) is verified above. QEMU supplies its own virt DT.
    images = json.loads(index.read_bytes())["images"]
    after = owned(index)
    check(os.path.samestat(before, after) and before.st_ctime_ns == after.st_ctime_ns)
    handoff = verify.HANDOFF
    unpacker = handoff["pin_unpacker"](args.tools / UNPACK, work)
    for name in PARTS:
        part = work / (name + ".img")
        record = images[part.name]
        check(owned(owner / part.name).st_size == record["size"] <= 64 << 20)
        shutil.copyfile(owner / part.name, part)
        with part.open("rb") as stream:
            check(hashlib.file_digest(stream, "sha256").hexdigest() == record["sha256"])
        handoff["checked"](work, [sys.executable, "-IB", unpacker, "--boot_img", part,
                                  "--out", name], "unpack")
    handoff["assemble"](work, board)
    verify.ramdisk(work, work / handoff["RAMDISKS"][1], board)


def command(work, accel):
    argv = preview.command(work, pair=False, headless=True, accel=accel)
    argv[argv.index("-initrd") + 1] = "initrd"
    argv[argv.index("-serial") + 1] = "stdio"
    index = argv.index("-append") + 1
    argv[index] = argv[index].replace("console=null", CONSOLE)
    return argv


def observe(vm, limit):
    # Keep only one partial line in memory. Allow a short grace interval for
    # conflicting output after the expected guard. Never print or save serial.
    deadline = time.monotonic() + limit
    tail, step, size = b"", 0, 0
    while vm.poll() is None:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            check(step == len(STEPS) and b"akita-compact:" not in tail)
            return
        if not select.select([vm.stdout], [], [], remaining)[0]:
            continue
        block = os.read(vm.stdout.fileno(), 8192)
        size += len(block)
        check(block and size <= 1 << 20)
        data = tail + block
        check(b"Kernel panic" not in data and b"Oops:" not in data)
        *lines, tail = data.split(b"\n")
        check(len(tail) <= 8192)
        for line in lines:
            if b"akita-compact:" in line:
                event = line[line.index(b"akita-compact:"):].rstrip(b"\r")
            elif re.search(rb"\bsystemd 255\b", line):
                event = b"systemd 255"
            else:
                continue
            check(step < len(STEPS) and STEPS[step] == event)
            step += 1
            if step == len(STEPS):
                deadline = time.monotonic() + .5
    raise ValueError


def run(args, work):
    env = {"PATH": os.environ["PATH"], "LC_ALL": "C", "HOME": str(work), "TMPDIR": str(work)}
    prepare(args, work, env)
    with subprocess.Popen(command(work, args.accel), env=env, cwd=work, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as vm:
        try:
            observe(vm, 180)
        finally:
            preview.stop([vm])


def main(argv=None):
    parser = Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("candidate", type=Path, help="Absolute private directory with boot, unsigned and owner")
    parser.add_argument("--factory", required=True, type=Path)
    parser.add_argument("--tools", required=True, type=Path)
    parser.add_argument("--accel", choices=("hvf", "kvm", "tcg"))
    args = parser.parse_args(argv)

    def interrupt(*_):
        raise KeyboardInterrupt

    previous = signal.signal(signal.SIGTERM, interrupt)
    mask = os.umask(0o077)
    try:
        with tempfile.TemporaryDirectory(prefix=".compact-handoff-") as temp:
            run(args, Path(temp).resolve())
    except (Exception, KeyboardInterrupt):
        print("Compact Akita handoff failed.", file=sys.stderr)
        return 1
    finally:
        os.umask(mask)
        signal.signal(signal.SIGTERM, previous)
    print("Compact Akita handoff passed. Expected wrong-board guard observed on QEMU virt.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
