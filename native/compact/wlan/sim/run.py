#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Run a trusted private Wi-Fi simulation bundle in diskless QEMU without a host NIC."""
import argparse
import hashlib
import os
from pathlib import Path
import select
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from compact import preview  # noqa: E402


LIMITS = {"Image": 64 << 20, "lab.cpio": 128 << 20, "SHA256SUMS": 256}
ANDROID_LIMITS = {"android.cpio": 128 << 20, "SHA256SUMS": 256}
STEPS = (
    b"QEMU_ONLY", b"SOFTWARE_RADIOS", b"MANJARO_ROOT", b"SYSTEMD", b"WPA2_AP",
    b"DHCP_AND_DNS_SERVER", b"SUPPLICANT", b"NETWORKMANAGER", b"AP_PEER", b"SEAT_USER",
    b"SEAT_ACTIVE", b"SEAT_MANAGER", b"SEAT_SCAN", b"SEAT_CONNECTING", b"SEAT_DHCP",
    b"SEAT_DNS", b"SEAT_VOLATILE", b"SEAT_IROH_TWO_PEERS", b"SEAT_DECLINED",
    b"SEAT_WPA2_CHAT_IN", b"SEAT_WPA2_CHAT_OUT", b"SEAT_RETIRED", b"SEAT_SUCCESS", b"END OK",
)
FAIL = "FAIL. Simulated Wi-Fi and chat checks failed."


def check(condition):
    if not condition:
        raise ValueError


class Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, FAIL + "\n")


def copy_bundle(bundle, work, limits):
    # The local sums check integrity only. Never take paths from the manifest.
    check(bundle.is_absolute() and bundle.resolve(strict=True) == bundle)
    folder = os.open(bundle, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(folder)
        check(info.st_uid == os.getuid() and stat.S_IMODE(info.st_mode) == 0o700)
        check(set(os.listdir(folder)) == set(limits))
        sums = bytearray()
        for name, limit in limits.items():
            info = os.stat(name, dir_fd=folder, follow_symlinks=False)
            check(info.st_uid == os.getuid() and info.st_mode == stat.S_IFREG | 0o600
                  and info.st_nlink == 1 and 0 < info.st_size <= limit)
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
            with os.fdopen(fd, "rb") as source:
                check(os.path.samestat(info, os.fstat(fd)))
                if name == "SHA256SUMS":
                    check(source.read(limit + 1) == sums)
                else:
                    digest = hashlib.sha256()
                    with (work / name).open("xb") as target:
                        while block := source.read(1 << 20):
                            check(target.tell() + len(block) <= info.st_size)
                            digest.update(block)
                            target.write(block)
                        check(target.tell() == info.st_size)
                    sums.extend(f"{digest.hexdigest()}  {name}\n".encode("ascii"))
                check(os.fstat(fd).st_ctime_ns == info.st_ctime_ns)
    finally:
        os.close(folder)


def stage(bundle, work, *, android_runtime=None):
    copy_bundle(bundle, work, LIMITS)
    base = work / "lab.cpio"
    with (work / "Image").open("rb") as image, base.open("rb") as ramdisk:
        check(image.read(64)[56:60] == b"ARM\x64" and ramdisk.read(6) == b"070701")
    if android_runtime is not None:
        check(base.stat().st_size % 512 == 0)
        copy_bundle(android_runtime, work, ANDROID_LIMITS)
        addon = work / "android.cpio"
        with addon.open("rb") as archive:
            check(addon.stat().st_size % 512 == 0 and archive.read(6) == b"070701")
            archive.seek(0)
            with base.open("ab") as target:
                shutil.copyfileobj(archive, target, length=1 << 20)
        addon.unlink()


def command(accel, *, art=False, voice=False):
    check(accel in ("hvf", "tcg", "kvm"))
    return [
        "qemu-system-aarch64", "-no-user-config", "-nodefaults", "-machine", f"virt,accel={accel}",
        # The ARM64 Android 35 runtime could not reserve LinearAlloc in a
        # 2 GiB guest. Leave room for the test runtime and its boot image.
        "-cpu", "max" if accel == "tcg" else "host", "-m", "4096M" if art else "1600M", "-smp", "2",
        "-nic", "none", "-display", "none", "-monitor", "none", "-serial", "stdio",
        "-object", "rng-builtin,id=rng0", "-device", "virtio-rng-pci,rng=rng0",
        "-no-reboot", "-kernel", "Image", "-initrd", "lab.cpio",
        "-append", "console=ttyAMA0 rdinit=/init net.ifnames=0 wlab.virtual=1 loglevel=4 "
                   "systemd.log_target=console systemd.log_level=notice systemd.unit=wlab.target panic=0"
                   + (" wlab.art=1" if art else "") + (" wlab.voice=1" if voice else ""),
    ]


def observe(vm, *, art=False, voice=False):
    # A journal prefix may precede WL:. Require exact complete records even
    # when the pipe splits a marker. Never echo or save any guest output.
    steps = list(STEPS)
    if art:
        steps.insert(steps.index(b"MANJARO_ROOT") + 1, b"ANDROID_ROOT")
        steps.insert(steps.index(b"SEAT_IROH_TWO_PEERS") + 1, b"SEAT_ART_BRIDGE")
    if voice:
        steps.insert(steps.index(b"SEAT_WPA2_CHAT_IN"), b"SEAT_WPA2_VOICE_IN")
        steps.insert(steps.index(b"SEAT_WPA2_CHAT_OUT"), b"SEAT_WPA2_VOICE_OUT")
    deadline = time.monotonic() + 180
    tail, step, total = b"", 0, 0
    while (remaining := deadline - time.monotonic()) > 0:
        if not select.select([vm.stdout], [], [], remaining)[0]:
            break
        block = os.read(vm.stdout.fileno(), 8192)
        if not block:
            check(vm.wait(timeout=1) == 0)
            break
        total += len(block)
        data = tail + block
        check(total <= 1 << 20 and b"Kernel panic" not in data and b"Oops:" not in data)
        *lines, tail = data.split(b"\n")
        check(len(tail) <= 8192)
        for line in lines:
            _, marker, label = line.partition(b"WL:")
            if marker:
                check(step < len(steps) and label.removesuffix(b"\r") == b" " + steps[step])
                step += 1
                if step == len(steps):
                    deadline = min(deadline, time.monotonic() + .5)
    check(step == len(steps) and b"WL:" not in tail and vm.poll() in (None, 0))


def run(args):
    with tempfile.TemporaryDirectory(prefix="wlan-sim-") as tmp:
        work = Path(tmp).resolve()
        stage(args.bundle, work, android_runtime=args.android_runtime)
        options = {"art": True} if args.android_runtime is not None else {}
        if args.voice:
            options["voice"] = True
        env = {"PATH": os.environ["PATH"], "TMPDIR": str(work), "HOME": str(work)}
        argv = command(args.accel or preview.accelerator(), **options)
        with subprocess.Popen(argv, cwd=work, env=env,
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as vm:
            try:
                observe(vm, **options)
            finally:
                preview.stop([vm])


def main(argv=None):
    parser = Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("bundle", type=Path, help="Absolute path to the private simulation bundle")
    parser.add_argument("--accel", choices=("hvf", "tcg", "kvm"))
    parser.add_argument("--android-runtime", type=Path, help="Absolute path to a private APK bridge add-on")
    parser.add_argument("--voice", action="store_true", help="Check voice calls with synthetic audio and no playback")
    args = parser.parse_args(argv)

    def interrupt(*_):
        raise KeyboardInterrupt

    previous = signal.signal(signal.SIGTERM, interrupt)
    mask = os.umask(0o077)
    try:
        run(args)
    except (Exception, KeyboardInterrupt):
        print(FAIL, file=sys.stderr)
        return 1
    finally:
        os.umask(mask)
        signal.signal(signal.SIGTERM, previous)
    if args.voice and args.android_runtime is not None:
        print("PASS. APK bridge, synthetic voice and chat over simulated Wi-Fi in QEMU. No Android UI or device.")
    elif args.voice:
        print("PASS. Synthetic voice and chat over simulated Wi-Fi in QEMU.")
    elif args.android_runtime is not None:
        print("PASS. APK bridge and two-way chat over simulated Wi-Fi in QEMU. No Android UI or device.")
    else:
        print("PASS. Simulated Wi-Fi and two-way chat completed in QEMU.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
