#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Exercise a synthetic headset call inside an offline ARM64 VM."""
import argparse
import importlib.util
import os
from pathlib import Path
import select
import signal
import subprocess
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
LIMITS = {"Image": 64 << 20, "runtime.cpio": 128 << 20, "SHA256SUMS": 256}
STEPS = (
    b"isolated", b"kernel", b"controllers", b"powered", b"paired", b"connected",
    b"iroh-connected", b"iroh-active", b"iroh-duplex", b"iroh-muted", b"iroh-resumed",
    b"iroh-text", b"iroh-return", b"iroh-ended", b"streams", b"complete",
)


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, REPO / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


sim = load("wlan_sim", "native/compact/wlan/sim/run.py")
base = load("wlan_build", "native/compact/wlan/sim/build.py")
guard = load("lab_guard", "audio/headset-lab/lab_guard.py")
check = sim.check


class Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, "FAIL. Invalid headset simulation arguments.\n")


def scripts():
    yield "init", 0o755, base.read(HERE / "init", 16 << 10)
    for name in ("main.conf", "bus.conf"):
        yield "etc/" + name, 0o644, base.read(HERE / name, 16 << 10)
    for name in ("lab", "lab_guard", "headset", "controllers", "blue_audio", "iroh_call", "voice_lab", "chat"):
        folder = REPO / "iroh/chat/linux" if name in ("voice_lab", "chat") else HERE
        yield f"opt/{name}.py", 0o644, base.read(folder / f"{name}.py", 256 << 10)


def stage(bundle, work):
    sim.copy_bundle(bundle, work, LIMITS)
    with (work / "Image").open("rb") as image, (work / "runtime.cpio").open("r+b") as ramdisk:
        check(image.read(64)[56:60] == b"ARM\x64" and ramdisk.read(6) == b"070701")
        check(ramdisk.seek(0, 2) % 512 == 0)
        base.newc(ramdisk, scripts(), directories=("etc", "opt"))


def command(accel):
    check(accel in ("hvf", "kvm", "tcg"))
    return [
        "qemu-system-aarch64", "-no-user-config", "-nodefaults", "-machine", f"virt,accel={accel}",
        "-cpu", "max" if accel == "tcg" else "host", "-m", "768M", "-smp", "3",
        "-nic", "none", "-display", "none", "-monitor", "none", "-serial", "stdio",
        "-object", "rng-builtin,id=rng0", "-device", "virtio-rng-pci,rng=rng0",
        "-no-reboot", "-kernel", "Image", "-initrd", "runtime.cpio", "-append", guard.COMMAND,
    ]


def observe(vm):
    deadline = time.monotonic() + 150
    tail, step, total = b"", 0, 0
    while (remaining := deadline - time.monotonic()) > 0:
        if not select.select([vm.stdout], [], [], remaining)[0]:
            break
        block = os.read(vm.stdout.fileno(), 8192)
        if not block:
            check(vm.wait(timeout=2) == 0)
            break
        total += len(block)
        data = tail + block
        check(total <= 1 << 20 and b"Kernel panic" not in data and b"Oops:" not in data)
        *lines, tail = data.split(b"\n")
        check(len(tail) <= 8192)
        for line in lines:
            check(len(line) <= 8192)
            if b"HF:" in line:
                check(step < len(STEPS) and line.removesuffix(b"\r") == b"HF: " + STEPS[step])
                step += 1
                if step == len(STEPS):
                    deadline = min(deadline, time.monotonic() + 2)
    check(step == len(STEPS) and b"HF:" not in tail and vm.poll() in (None, 0))


def run(bundle, accel):
    with tempfile.TemporaryDirectory(prefix="headset-sim-") as tmp:
        work = Path(tmp).resolve()
        stage(bundle, work)
        env = {"PATH": os.environ["PATH"], "HOME": str(work), "TMPDIR": str(work)}
        argv = command(accel or sim.preview.accelerator())
        with subprocess.Popen(argv, cwd=work, env=env, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as vm:
            try:
                observe(vm)
            finally:
                sim.preview.stop([vm])


def main(argv=None):
    parser = Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("bundle", type=Path, help="Absolute path to the private headset runtime")
    parser.add_argument("--accel", choices=("hvf", "kvm", "tcg"))
    args = parser.parse_args(argv)

    def interrupt(*_):
        raise KeyboardInterrupt

    previous = signal.signal(signal.SIGTERM, interrupt)
    mask = os.umask(0o077)
    try:
        run(args.bundle, args.accel)
    except (Exception, KeyboardInterrupt):
        print("FAIL. Could not verify the virtual headset call.", file=sys.stderr)
        return 1
    finally:
        os.umask(mask)
        signal.signal(signal.SIGTERM, previous)
    print("PASS. Virtual Bluetooth headset, two-way Iroh audio, mute, resume, text and a return call in QEMU.")
    print("This used generated audio and virtual controllers only.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
