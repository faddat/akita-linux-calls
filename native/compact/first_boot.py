# SPDX-License-Identifier: GPL-2.0-only
"""Claim one fresh embedded seat before launching an initially locked Phosh."""
import os
from pathlib import Path
import re
import resource
import runpy
import stat
import subprocess
import sys
import time


RELEASE = "7.3.0-rc6-akita-lab2-03014b76-display330-tmu"
RUNTIME = Path("/run/user/1000")
KEYPAD = "akita-keypad.service"
CONFIG = Path("/run/akita-keypad.ini")
ENROLL = "/usr/local/lib/akita/compact/enroll-supervisor"
CMD = ("systemctl", "--no-ask-password")


def require(condition):
    if not condition:
        raise ValueError("Embedded seat guard failed")


def model(root):
    path = root / "etc/akita-compact-mode"
    info = path.lstat()
    require(info.st_uid == info.st_gid == 0 and stat.S_ISREG(info.st_mode)
            and stat.S_IMODE(info.st_mode) == 0o444)
    profile = path.read_bytes()
    require((root / "run/akita/boot-source").read_bytes() == b"embedded\n"
            and (root / "run/akita/model").read_bytes() == profile)
    compatible = (root / "proc/device-tree/compatible").read_bytes()
    args = (root / "proc/cmdline").read_bytes().split()
    lab = sorted(arg for arg in args if arg.startswith((b"akita.lab", b"akita.panel", b"akita.peer")))
    require(b"--" not in args)
    if profile == b"virt\n":
        require(compatible == b"linux,dummy-virt\0" and len(lab) == 3
                and lab[:2] == [b"akita.lab=virt", b"akita.panel=portrait"]
                and lab[2] in (b"akita.peer=1", b"akita.peer=2"))
        return "virt"
    require(profile == b"akita\n" and compatible == b"google,zuma-akita\0google,zuma\0" and not lab)
    return "akita"


def wait_for(check, limit):
    end = time.monotonic() + limit
    while time.monotonic() < end:
        try:
            value = check()
            if value:
                return value
        except (FileNotFoundError, subprocess.CalledProcessError):
            pass
        time.sleep(.2)
    raise TimeoutError


def command(*args, timeout=12, check=True, input=None):
    return subprocess.run(args, check=check, timeout=timeout,
                          **({"stdin": subprocess.DEVNULL} if input is None else {"input": input}),
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL).stdout.strip()


def handset_processes():
    for proc in Path("/proc").glob("[0-9]*"):
        try:
            if proc.stat().st_uid == 1000:
                yield int(proc.name), os.readlink(proc / "exe")
        except (FileNotFoundError, ProcessLookupError):
            continue


def active_compositor():
    sock = (RUNTIME / "wayland-0").lstat()
    info = RUNTIME.lstat()
    require(stat.S_ISDIR(info.st_mode) and stat.S_IMODE(info.st_mode) == 0o700 and info.st_uid == 1000)
    require(stat.S_ISSOCK(sock.st_mode) and sock.st_uid == 1000)
    require(len([p for p in RUNTIME.glob("wayland-*") if p.is_socket()]) == 1)
    pid = int(command(*CMD, "show", KEYPAD, "-p", "MainPID", "--value"))
    allowed = {"/usr/lib/systemd/systemd", "/usr/bin/dbus-broker", "/usr/bin/dbus-broker-launch",
               "/usr/bin/dbus-daemon", "/usr/lib/systemd/systemd-executor"}
    apps = [(proc, path) for proc, path in handset_processes() if path not in allowed]
    require(pid > 1 and apps == [(pid, "/usr/bin/phoc")])
    return pid


def stop_compositor():
    command(*CMD, "stop", KEYPAD, timeout=15)
    # This is the only login on this fresh, volatile root. End its scope,
    # bus and runtime directory before the desktop claims the same VT.
    command("loginctl", "terminate-user", "1000", check=False)
    wait_for(lambda: not RUNTIME.exists() and not list(handset_processes()), 18)
    require(command(*CMD, "show", KEYPAD, "-p", "MainPID", "--value") == b"0")
    CONFIG.unlink()


def get_pin(display, virtual, pin):
    mode = "mode = 1080x2400\n" if virtual else ""
    with CONFIG.open("x") as f:
        f.write(f"[output:{display}]\n{mode}scale = 3\n")
        os.fchmod(f.fileno(), 0o644)
    try:
        command(*CMD, "start", KEYPAD, timeout=25)
        pid = wait_for(active_compositor, 25)
        print("akita-compact: KEYPAD_READY", flush=True)
        with subprocess.Popen([ENROLL], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, env={}) as proc:
            try:
                status = proc.wait(timeout=185)
                require(status == 0 and active_compositor() == pid)
                length = proc.stdout.readinto(pin)
                require(length and re.fullmatch(rb"[0-9]{8,12}\n", memoryview(pin)[:length])
                        and not proc.stdout.read(1))
                return length
            finally:
                if proc.poll() is None:
                    proc.kill()
    finally:
        stop_compositor()


def locked_start():
    # Phosh 0.37 does not set login1 LockedHint on its initial lock screen.
    # Check the actual process and its mandatory --locked startup option,
    # not a blanking flag or a claim about the current state after a swipe.
    session = command("loginctl", "show-user", "1000", "-p", "Display", "--value")
    if not re.fullmatch(rb"[ac]?[0-9]+", session):
        return False
    fields = command("loginctl", "show-session", session.decode("ascii"),
                     "-p", "User", "-p", "Active", timeout=3)
    if set(fields.splitlines()) != {b"User=1000", b"Active=yes"}:
        return False
    shells = [pid for pid, path in handset_processes() if path == "/usr/lib/phosh/phosh"]
    if len(shells) != 1:
        return False
    return Path(f"/proc/{shells[0]}/cmdline").read_bytes() == b"/usr/lib/phosh/phosh\0--locked\0"


def revoke():
    try:
        command(*CMD, "stop", "phosh.service", timeout=20, check=False)
    finally:
        command("passwd", "-l", "handset")
        require(command("passwd", "-S", "handset").split()[1] == b"L")


def set_password(pin):
    frame = bytearray(b"handset:")
    try:
        frame.extend(pin)
        command("chpasswd", input=frame)
    finally:
        frame[:] = bytes(len(frame))


def main():
    os.umask(0o077)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    os.environ.clear()
    os.environ.update(PATH="/usr/bin:/bin", LC_ALL="C")
    phase = "GUARDS"
    root = Path("/")
    pin = bytearray(14)
    changed = False
    try:
        require(len(sys.argv) == 1 and os.getuid() == os.geteuid() == 0 and os.uname().release == RELEASE)
        virtual = model(root) == "virt"
        seat = runpy.run_path("/usr/local/bin/akita-start-seat")
        seat["check_runtime"]()
        require(not RUNTIME.exists() and not list(handset_processes()))
        require(not os.path.lexists("/run/akita/seat-started"))
        Path("/run/akita/compact-setup").mkdir(mode=0o700)
        phase = "DISPLAY"
        kind = "Virtual" if virtual else "DSI"
        wait_for(lambda: list(Path("/sys/class/drm").glob(f"card*-{kind}-*")), 20)
        if not virtual:
            runpy.run_path("/usr/local/lib/akita/connector.py")["query_embedded"]()
        display = seat["connected_display"](root, virtual)
        phase = "PIN_SETUP"
        length = get_pin(display, virtual, pin)
        phase = "RECHECK"
        seat["check_runtime"]()
        require((model(root) == "virt") == virtual and seat["connected_display"](root, virtual) == display)
        Path("/run/akita/seat-started").mkdir(mode=0o700)
        os.umask(0o022)
        seat["configure"](display, virtual)
        phase = "ACTIVATION"
        changed = True
        set_password(memoryview(pin)[:length])
        pin[:] = bytes(len(pin))
        phase = "PHOSH"
        seat["start"]()
        phase = "SCREEN_LOCK"
        wait_for(locked_start, 12)
        Path("/run/akita/seat-ready").mkdir(mode=0o700)
        print("akita-compact: PHOSH_LOCKED_START", flush=True)
        return 0
    except Exception:
        print("akita-compact: STOP " + phase, flush=True)
        if changed:
            revoke()
        return 1
    finally:
        pin[:] = bytes(len(pin))


if __name__ == "__main__":
    raise SystemExit(main())
