#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Boot two independent diskless AArch64 guests on an isolated point-to-point LAN."""
import argparse
import concurrent.futures
import os
from pathlib import Path
import platform
import signal
import subprocess
import sys
import time

NAMES = ("one", "two")
MARKER = b"akita-lab: AKITA_WAITING virt 10.0.2.15"


def guest_dir(folder, name):
    """A mixed pair carries guest two's own kernel, root and client key."""
    if name == "two" and (folder / name / "Image").is_file():
        return folder / name
    return folder


def require_private(folder):
    if folder.stat().st_uid != os.getuid() or folder.stat().st_mode & 0o077:
        raise ValueError(f"Expected own mode-0700 working directory: {folder}")
    if any(ch in str(folder) for ch in '\n"\\%'):
        raise ValueError("Unsafe SSH config path")
    for name in ("Image", "root.sqfs", "client",
                 *(f"{n}/{f}" for n in NAMES for f in ("host.pub", "initramfs.cpio.lz4"))):
        p = folder / name
        if not p.is_file() or p.is_symlink() or not p.stat().st_size:
            raise ValueError(f"Missing regular lab input: {name}")
    for name in NAMES:
        if (folder / name).is_symlink():
            raise ValueError("Refusing linked guest directory")
    if any(os.path.lexists(folder / "two" / x) for x in ("Image", "root.sqfs", "client", "client.pub")):
        for filename in ("Image", "root.sqfs", "client", "client.pub"):
            path = folder / "two" / filename
            if not path.is_file() or path.is_symlink() or not path.stat().st_size:
                raise ValueError("Incomplete second guest bundle")
    for name in NAMES:
        key = guest_dir(folder, name) / "client"
        if key.stat().st_mode & 0o077 or key.stat().st_uid != os.getuid():
            raise ValueError("The client key must be private")


def ssh_config(folder):
    known, config = [], []
    for i, name in enumerate(NAMES, 1):
        key = (folder / name / "host.pub").read_text().split()
        if len(key) < 2 or key[0] != "ssh-ed25519":
            raise ValueError("Expected the public key from build-initramfs.sh")
        known.append(f"akita-{name} {key[0]} {key[1]}\n")
        for receiver in (False, True):
            port = 26250 + i * 2 - int(receiver)
            alias = f"akita-{name}" + ("-load" if receiver else "")
            client = guest_dir(folder, name) / "client"
            config.append(f'Host {alias}\n  Port {port}\n  HostKeyAlias akita-{name}\n  IdentityFile "{client}"\n')
    if known[0].split()[2] == known[1].split()[2]:
        raise ValueError("Use separate per-machine host keys")
    config.append(f"""Host akita-*
  HostName 127.0.0.1
  User root
  IdentitiesOnly yes
  IdentityAgent none
  BatchMode yes
  ConnectTimeout 5
  ConnectionAttempts 1
  UserKnownHostsFile "{folder}/known_hosts"
  GlobalKnownHostsFile /dev/null
  StrictHostKeyChecking yes
  CheckHostIP no
  ClearAllForwardings yes
  LogLevel ERROR
""")
    (folder / "known_hosts").write_text("".join(known))
    (folder / "ssh_config").write_text("".join(config))


def command(i, accel, portrait=False, windows=False, silent=False, *, wired=False):
    name = NAMES[i-1]
    cpu = "max" if accel == "tcg" else "host"
    server = "on" if i == 1 else "off"
    lan = "wire.sock" if wired and i == 2 else "calls.sock"
    base = 26250 + 2*i
    display = ("cocoa" if sys.platform == "darwin" else "gtk") if windows else "none"
    panel = "1080,yres=2400" if portrait else "720,yres=1600"
    panel_arg = " akita.panel=portrait" if portrait else ""
    console = "null" if silent else "ttyAMA0"
    # No host bridges, tap devices, disks, USB passthrough, microphones or sound output.
    return [
        "qemu-system-aarch64", "-machine", f"virt,accel={accel}", "-cpu", cpu,
        "-smp", "2", "-m", "4G", "-name", f"akita-{name}", "-nodefaults", "-no-reboot",
        "-display", display, "-serial", f"file:{name}/console.log", "-monitor", "none",
        "-qmp", f"unix:{name}/qmp.sock,server=on,wait=off",
        "-kernel", str(guest_dir(Path("."), name) / "Image"), "-initrd", f"{name}/initramfs.cpio.lz4",
        "-append", f"console={console} rdinit=/init akita.lab=virt akita.peer={i} net.ifnames=0 panic=0{panel_arg}",
        "-netdev", "user,id=ctl,restrict=on,ipv6=off,"
        f"hostfwd=tcp:127.0.0.1:{base-1}-:2222,hostfwd=tcp:127.0.0.1:{base}-:2223",
        "-device", f"virtio-net-pci,netdev=ctl,mac=52:54:00:ab:22:0{i},addr=01",
        "-netdev", f"stream,id=lan,addr.type=unix,addr.path={lan},server={server}",
        "-device", f"virtio-net-pci,netdev=lan,mac=52:54:00:aa:77:0{i},addr=02",
        "-object", "rng-random,filename=/dev/urandom,id=rng0", "-device", "virtio-rng-pci,rng=rng0",
        "-device", f"virtio-gpu-pci,xres={panel}", "-device", "qemu-xhci",
        "-device", "usb-tablet", "-device", "usb-kbd",
    ]


def wait_until(check, procs, limit, what):
    end = time.monotonic() + limit
    while not check():
        if any(p.poll() is not None for p in procs):
            raise RuntimeError(f"QEMU stopped during {what}. See the per-guest logs.")
        if time.monotonic() > end:
            raise TimeoutError(f"Timed out waiting for {what}. See the per-guest logs.")
        time.sleep(0.25)


def ssh(name, args, **opts):
    return subprocess.run(["ssh", "-F", "ssh_config", f"akita-{name}", *args],
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, **opts)


def load(name, procs, limit, silent=False):
    log = Path(name, "console.log")
    if not silent:
        wait_until(lambda: log.exists() and MARKER in log.read_bytes(), procs, limit, name + " loader")
    loader = name + "-load"
    # A wrong command and a truncated root must be rejected before boot can proceed.
    def receiver_ready():
        probe = ssh(loader, ["uname"], input=b"", timeout=12)
        if silent and probe.returncode == 255 and any(s in probe.stderr.lower() for s in (
                b"connection refused", b"connection reset", b"connection closed", b"timed out")):
            return False
        if probe.returncode != 64:
            raise RuntimeError(f"{name} loader command restriction failed ({probe.returncode}): {probe.stderr!r}")
        return True
    wait_until(receiver_ready, procs, limit, name + " pinned receiver")
    probe = ssh(loader, ["load-root"], input=b"invalid", timeout=12)
    if probe.returncode != 65 or b"wrong length" not in probe.stderr:
        raise RuntimeError(f"{name} loader accepted bad input or failed: {probe.stderr!r}")
    print(f"{name}: guest loader rejected both probes, transferring squashfs", flush=True)
    with (guest_dir(Path("."), name) / "root.sqfs").open("rb") as root:
        upload = ssh(loader, ["load-root"], stdin=root, timeout=320)
    if upload.returncode or b"AKITA_ROOT_VERIFIED" not in upload.stdout:
        raise RuntimeError(f"{name} root transfer failed: {upload.stderr!r}")
    print(f"{name}: root verified in guest RAM", flush=True)
    if not silent:
        wait_until(lambda: b"AKITA_MANJARO virt" in log.read_bytes(), procs, limit, name + " systemd")
    check = ('set -e; grep -Eq \'^ID="?manjaro-arm"?$\' /etc/os-release; '
             'test "$(cat /proc/1/comm)" = systemd; test "$(uname -m)" = aarch64; '
             'test "$(findmnt -no FSTYPE /)" = overlay; test -z "$(ip route show default)"; '
             'test -z "$(ip -6 route show default)"; test ! -e /dev/sda; test ! -e /dev/vda; '
             'test "$(findmnt -no FSTYPE /run/akita/lower)" = squashfs; '
             'ip -o -4 addr show dev eth1; uname -r; pacman -Q baresip phosh alsa-utils')
    if silent:
        check += "; grep -qw 'console=null' /proc/cmdline"
    def ready():
        response = ssh(name, [check], timeout=12)
        Path(name, "check.log").write_bytes(response.stdout + response.stderr)
        return response.returncode == 0
    wait_until(ready, procs, limit, name + " private SSH and Manjaro checks")
    print(f"{name}: verified Manjaro on overlay with no default route", flush=True)


def mobile(name, low_data=False, registered=False, tls=False, iro=False):
    peer = NAMES.index(name) + 1
    option = " --low-data" if low_data else ""
    if registered:
        option += " --registered"
    if tls:
        option += " --tls"
    launcher = "/usr/local/bin/akita-lab-ui"
    if iro:
        if option:
            raise ValueError("Iroh uses its own Opus audio and pairing")
        launcher = "/opt/akita-iroh/lab-ui"
        option = " --iroh"
    result = ssh(name, [f"{launcher} {peer}{option}"], timeout=70)
    if result.returncode:
        raise RuntimeError(f"Mobile session failed on {name}: {result.stderr!r}")
    print(f"Started Phosh and the lab dialer on {name}", flush=True)


def wire_arguments(folder, delay, loss):
    if delay is None and loss is None:
        return []
    import wire
    for path in (wire.SECOND, wire.FLAG, wire.REPORT):
        if os.path.lexists(folder / path):
            raise ValueError(f"Use a fresh directory for link tests. Found {path}")
    # Check both directions before starting either VM.
    wire.values("0" if delay is None else delay, 5000)
    wire.values("0" if loss is None else loss, 1_000_000)
    return [sys.executable, "-I", str(Path(wire.__file__).resolve()), "--delay-ms",
            delay or "0", "--loss-every", loss or "0"]


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--delay-ms", metavar="MS[,MS]", help="Simulate per-direction one-way delay on the private LAN")
    parser.add_argument("--loss-every", metavar="N[,N]", help="Drop each Nth private LAN frame in each direction")
    parser.add_argument("folder", type=Path)
    parser.add_argument("--accel", choices=("hvf", "kvm", "tcg"), default=(
        "hvf" if sys.platform == "darwin" and platform.machine() == "arm64" else
        "kvm" if platform.machine() == "aarch64" and Path("/dev/kvm").exists() else "tcg"))
    parser.add_argument("--mobile", action="store_true", help="Start Phosh and the two lab dialers")
    parser.add_argument("--low-data", action="store_true", help="Use Opus only on both mobile lab phones")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--tls", action="store_true", help="Direct virtual SIP over TLS with DTLS-SRTP media")
    mode.add_argument("--iroh", type=Path, metavar="BINARY", help="Use a trusted local Linux ARM64 Iroh binary and Opus")
    mode.add_argument("--pbx", type=Path, metavar="DIR", help="Use a trusted private Kamailio kit and two test accounts")
    parser.add_argument("--portrait", action="store_true", help="Use a 1080 x 2400 virtual panel at 3x")
    parser.add_argument("--no-console", action="store_true", help="Test the console=null RAM boot path")
    parser.add_argument("--windows", action="store_true", help="Show the two QEMU displays")
    args = parser.parse_args()
    if (args.low_data or args.pbx or args.tls) and not args.mobile:
        parser.error("--low-data, --pbx and --tls require --mobile")
    direct = None
    if args.iroh:
        if not args.mobile or args.low_data:
            parser.error("--iroh requires --mobile and already selects Opus")
        import virtual_iroh
        direct = virtual_iroh.kit(args.iroh)
    kit = None
    if args.tls:
        import virtual_tls
    if args.pbx:
        from virtual_pbx import load_kit, provision
        kit = load_kit(args.pbx)
    os.umask(0o077)
    folder = args.folder.resolve(strict=True)
    require_private(folder)
    try:
        wire_cmd = wire_arguments(folder, args.delay_ms, args.loss_every)
    except (argparse.ArgumentTypeError, ValueError) as exc:
        parser.error(str(exc))
    os.chdir(folder)
    if any(os.path.lexists(p) for p in ("calls.sock", "one/qmp.sock", "two/qmp.sock")):
        raise SystemExit("Socket already present. Use a fresh working directory.")
    ssh_config(folder)
    procs = []
    def terminate(_signum, _frame):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, terminate)
    try:
        for i, name in enumerate(NAMES, 1):
            Path(name, "console.log").write_bytes(b"")
            with open(f"{name}/qemu.log", "wb") as err:
                argv = command(i, args.accel, args.portrait, args.windows, args.no_console, wired=bool(wire_cmd))
                procs.append(subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=err, stderr=subprocess.STDOUT))
            if i == 1:
                wait_until(Path("calls.sock").is_socket, procs, 15, "private virtual LAN")
                if wire_cmd:
                    procs.append(subprocess.Popen(wire_cmd, stdin=subprocess.DEVNULL))
                    wait_until(Path("wire.sock").is_socket, procs, 15, "virtual link simulator")
                    print("Virtual link enabled. Aggregate counts in wire.json.", flush=True)
        limit = 240 if args.accel == "tcg" else 75
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            jobs = [pool.submit(load, n, procs, limit, args.no_console) for n in NAMES]
            for job in jobs:
                job.result()
            if kit:
                provision(kit, ssh)
            if args.tls:
                virtual_tls.provision(ssh)
            if direct:
                virtual_iroh.provision(direct, ssh)
            if args.mobile:
                list(pool.map(mobile, NAMES, [args.low_data] * 2, [bool(kit)] * 2,
                              [args.tls] * 2, [bool(direct)] * 2))
        print(f"Ready. Use ssh -F '{folder}/ssh_config' akita-one or akita-two.", flush=True)
        print("Power off both guests with systemctl poweroff or press Ctrl+C here.", flush=True)
        if wire_cmd:
            while all(p.poll() is None for p in procs):
                time.sleep(0.2)
            if procs[1].poll() not in (None, 0):
                raise SystemExit("Link simulator stopped with an error")
        else:
            for p in procs:
                p.wait()
    except KeyboardInterrupt:
        pass
    finally:
        for p in procs:
            if p.poll() is None:
                p.terminate()
        for p in procs:
            try:
                p.wait(timeout=10)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()


if __name__ == "__main__":
    main()
