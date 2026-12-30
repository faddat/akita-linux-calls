#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Run the private peer lab in diskless ARM64 QEMU without a network adapter."""

import argparse
import importlib.util
import io
import os
from pathlib import Path
import select
import signal
import subprocess
import sys
import tempfile
import time


HERE = Path(__file__).resolve().parent
REPO = HERE.parents[4]
LIMITS = {"Image": 64 << 20, "runtime.cpio": 127 << 20, "SHA256SUMS": 256}
RESULTS = {
    "voice": "Direct and relay sessions, synthetic calls, mute, resume and chat.",
    "handover": "One chat moved from direct to relay and continued after UDP was restored.",
    "voice-handover": "A synthetic call recovered over relay. The chat stayed connected.",
}
SOURCES = (
    "iroh/chat/tests/peer_lab/run.py",
    "iroh/chat/tests/peer_lab/handover.py",
    "iroh/chat/tests/peer.py",
    "iroh/chat/tests/relay_voice.py",
    "iroh/chat/tests/voice.py",
    "iroh/chat/linux/chat.py",
    "iroh/relay/fallback.py",
    "iroh/transport/tests/loopback.py",
)


def load(name):
    path = REPO / "native/compact/wlan/sim" / (name + ".py")
    spec = importlib.util.spec_from_file_location("wlan_" + name, path)
    module = importlib.util.module_from_spec(spec)
    original = sys.path[:]
    try:
        spec.loader.exec_module(module)
    finally:
        sys.path[:] = original
    return module


sim = load("run")
base = load("build")
check = sim.check


class Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, "FAIL. Invalid peer lab arguments.\n")


class GuestRefused(ValueError):
    """Only the number of verified checkpoints can affect the failure message."""

    def __init__(self, step):
        self.stage = ("isolation", "kernel setup", "test selection", "peer checks")[step]
        super().__init__(self.stage)


def overlay():
    """Preserve the relative paths used by the existing isolated test scripts."""
    files = [("init", 0o755, base.read(HERE / "init", 16 << 10))]
    directories = set()
    for source in SOURCES:
        name = Path("opt/repo") / source
        directories.update(str(p) for p in name.parents if p != Path("."))
        files.append((str(name), 0o644, base.read(REPO / source, 256 << 10)))
    data = io.BytesIO()
    base.newc(data, files, directories=sorted(directories))
    check(data.tell() <= 1 << 20)
    return data.getvalue()


def stage(bundle, work):
    sim.copy_bundle(bundle, work, LIMITS)
    with (work / "Image").open("rb") as image, (work / "runtime.cpio").open("r+b") as initrd:
        check(image.read(64)[56:60] == b"ARM\x64" and initrd.read(6) == b"070701")
        check(initrd.seek(0, 2) % 512 == 0)
        initrd.write(overlay())


def command(accel, mode):
    check(accel in ("hvf", "kvm", "tcg") and mode in RESULTS)
    return [
        "qemu-system-aarch64", "-no-user-config", "-nodefaults", "-no-reboot",
        "-machine", f"virt,accel={accel}", "-cpu", "max" if accel == "tcg" else "host",
        "-m", "768M", "-smp", "3", "-nic", "none", "-display", "none",
        "-monitor", "none", "-serial", "stdio",
        "-object", "rng-builtin,id=rng0", "-device", "virtio-rng-pci,rng=rng0",
        "-kernel", "Image", "-initrd", "runtime.cpio",
        "-append", f"console=ttyAMA0 rdinit=/init mm.peer={mode} loglevel=3 panic=0",
    ]


def observe(vm, mode):
    """Consume a bounded serial stream. Guest strings never become host output."""
    check(mode in RESULTS)
    steps = (b"isolated", b"kernel", mode.encode("ascii"), b"complete")
    deadline = time.monotonic() + 300
    tail, total, step = b"", 0, 0
    while True:
        remaining = deadline - time.monotonic()
        check(remaining > 0 and select.select([vm.stdout], [], [], remaining)[0])
        block = os.read(vm.stdout.fileno(), 8192)
        if not block:
            check(step == len(steps) and b"PL:" not in tail and vm.wait(timeout=3) == 0)
            return
        total += len(block)
        data = tail + block
        check(total <= 1 << 20 and b"Kernel panic" not in data and b"Oops:" not in data)
        *lines, tail = data.split(b"\n")
        check(len(tail) <= 8192)
        for line in lines:
            check(len(line) <= 8192)
            if b"PL:" in line:
                check(step < len(steps))
                if line.removesuffix(b"\r") == b"PL: refused":
                    raise GuestRefused(step)
                check(line.removesuffix(b"\r") == b"PL: " + steps[step])
                step += 1
                if step == len(steps):
                    deadline = min(deadline, time.monotonic() + 10)


def run(bundle, accel, mode):
    argv = command(accel or sim.preview.accelerator(), mode)
    with tempfile.TemporaryDirectory(prefix="peer-lab-") as tmp:
        work = Path(tmp).resolve()
        stage(bundle, work)
        env = {"PATH": os.environ["PATH"], "HOME": str(work), "TMPDIR": str(work)}
        with subprocess.Popen(argv, cwd=work, env=env, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as vm:
            try:
                observe(vm, mode)
            finally:
                sim.preview.stop([vm])


def main(argv=None):
    parser = Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("bundle", type=Path, help="Absolute path to a trusted private bundle")
    parser.add_argument("--accel", choices=("hvf", "kvm", "tcg"))
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--handover", action="store_const", dest="mode", const="handover",
                       help="Interrupt UDP and restore it during one text chat")
    modes.add_argument("--voice-handover", action="store_const", dest="mode", const="voice-handover",
                       help="Interrupt UDP during a synthetic call and restore it after hangup")
    parser.set_defaults(mode="voice")
    args = parser.parse_args(argv)

    def interrupt(*_):
        raise KeyboardInterrupt

    previous = signal.signal(signal.SIGTERM, interrupt)
    mask = os.umask(0o077)
    try:
        run(args.bundle, args.accel, args.mode)
    except GuestRefused as error:
        print(f"FAIL. Offline guest failed during {error.stage}.", file=sys.stderr)
        return 1
    except (Exception, KeyboardInterrupt):
        print("FAIL. Could not verify the offline peer lab in QEMU.", file=sys.stderr)
        return 1
    finally:
        os.umask(mask)
        signal.signal(signal.SIGTERM, previous)
    print("PASS. Offline QEMU peer lab.", RESULTS[args.mode])
    return 0


if __name__ == "__main__":
    sys.exit(main())
