#!/usr/bin/python3 -I
# SPDX-License-Identifier: GPL-2.0-only
"""Start a PIN-protected Phosh session once in a freshly booted RAM root."""
import argparse
import os
from pathlib import Path
import re
import runpy
import subprocess
import sys
import time


def require(condition, description):
    if not condition:
        raise ValueError(description)


def output(*argv, timeout=10):
    return subprocess.check_output(argv, text=True, timeout=timeout, stdin=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL).strip()


def platform_display(root, virtual):
    """Select a single supported connector. Never set a physical mode or refresh rate."""
    compat = (root / "proc/device-tree/compatible").read_bytes().rstrip(b"\0").split(b"\0")
    transport = (root / "run/akita/transport").read_text().strip()
    flags = (root / "proc/cmdline").read_text().split()
    if virtual:
        require(compat == [b"linux,dummy-virt"] and transport == "virt eth0 10.0.2.15"
                and {"akita.lab=virt", "akita.panel=portrait"} <= set(flags),
                "Use a fresh portrait virtual guest")
    else:
        require(b"google,zuma-akita" in compat and transport == "akita usb0 169.254.42.1"
                and "akita.lab=virt" not in flags, "Expected an Akita NCM RAM session")
    return connected_display(root, virtual)


def connected_display(root, virtual):
    """Check storage and panel after the caller authenticates its boot profile."""
    kind = "Virtual" if virtual else "DSI"
    for entry in (root / "sys/block").iterdir():
        if not (virtual and entry.name == "mtdblock0"):
            require(re.fullmatch(r"(?:ram|loop|zram)[0-9]+", entry.name), "Unexpected block device")
    displays = []
    for connector in (root / "sys/class/drm").glob("card*-*"):
        if not re.fullmatch(r"card[0-9]+-" + kind + r"-[0-9]+", connector.name):
            continue
        if (connector / "status").read_text().strip() != "connected":
            continue
        if "1080x2400" in (connector / "modes").read_text().splitlines():
            displays.append(connector.name.split("-", 1)[1])
    require(len(displays) == 1, "Expected one connected 1080x2400 display")
    return displays[0]


def check_runtime():
    require(os.geteuid() == 0 and os.uname().machine == "aarch64", "Expected a local ARM64 root session")
    require(Path("/proc/1/comm").read_text().strip() == "systemd" and
            re.search(r'^ID="?manjaro-arm"?$', Path("/etc/os-release").read_text(), re.M),
            "Expected systemd on Manjaro ARM")
    for path, kind in (("/", "overlay"), ("/run", "tmpfs"), ("/run/akita/lower", "squashfs")):
        require(output("findmnt", "-n", "-o", "FSTYPE", "--mountpoint", path) == kind, "Expected RAM lab")
    require("upperdir=/run/akita/upper" in output("findmnt", "-n", "-o", "OPTIONS", "--mountpoint", "/").split(",")
            and "ro" in output("findmnt", "-n", "-o", "OPTIONS", "--mountpoint", "/run/akita/lower").split(","),
            "Expected a volatile upper layer and read-only base")
    require(not output("ip", "-4", "route", "show", "default")
            and not output("ip", "-6", "route", "show", "default"), "Unexpected default route")
    require(output("id", "-u", "handset") == "1000"
            and output("passwd", "-S", "handset").split()[1] == "L", "Expected a new locked handset account")
    require(output("systemctl", "show", "phosh.service", "-p", "ActiveState", "--value") == "inactive"
            and not Path("/run/systemd/user/sm.puri.Phosh.service.d/akita-lab.conf").exists(),
            "Start from a fresh boot without the automated call lab")


def read_pin(source):
    pin = source.readline(14)
    require(re.fullmatch(rb"[0-9]{8,12}\n", pin) and not source.read(1), "Expected one 8 to 12 digit PIN")
    return pin


def configure(connector, virtual):
    # The normal session starts locked. Keep idle locking and the distro's
    # user unit intact. No session override or autostart for the dialer.
    Path("/etc/phosh").mkdir(exist_ok=True)
    phoc = Path("/etc/phosh/phoc.ini")
    mode = "mode = 1080x2400\n" if virtual else ""
    with phoc.open("x") as stream:
        stream.write(f"[output:{connector}]\n{mode}scale = 3\n")
    service = Path("/run/systemd/system/phosh.service.d")
    service.mkdir(exist_ok=True)
    with (service / "akita-seat.conf").open("x") as stream:
        stream.write("[Service]\nEnvironment=WLR_RENDERER=pixman\n")


def start():
    output("systemctl", "daemon-reload")
    output("systemctl", "start", "phosh.service", timeout=40)
    account = ("runuser", "-u", "handset", "--", "env", "XDG_RUNTIME_DIR=/run/user/1000",
               "DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus", "LANG=C.UTF-8")
    deadline = time.monotonic() + 25
    while time.monotonic() < deadline:
        if Path("/run/user/1000/bus").is_socket() and Path("/run/user/1000/wayland-0").is_socket():
            try:
                session = output("loginctl", "show-user", "handset", "-p", "Display", "--value")
                if (session and output("loginctl", "show-session", session, "-p", "Name", "--value") == "handset"
                        and output(*account, "systemctl", "--user", "is-active", "sm.puri.Phosh.service") == "active"):
                    break
            except subprocess.CalledProcessError:
                pass
        time.sleep(0.25)
    else:
        raise RuntimeError("No active Phosh session")
    # Compact installs its favorites in gschemas.compiled without the source override.
    if not (Path("/usr/share/glib-2.0/schemas/99_akita-apps.gschema.override").is_file()
            or Path("/etc/akita-compact-mode").is_file()):
        output(*account, "gsettings", "set", "sm.puri.phosh", "favorites", "['org.akita.Calls.desktop']")
    require(output(*account, "gsettings", "get", "org.gnome.desktop.screensaver", "lock-enabled") == "true",
            "Screen lock setting unavailable")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--virtual", action="store_true", help="Fresh QEMU portrait guest only")
    mode.add_argument("--akita", action="store_true", help="Already running Akita NCM RAM lab only")
    args = parser.parse_args()
    os.umask(0o022)
    os.environ.update(PATH="/usr/bin:/bin", LC_ALL="C")
    try:
        require(not sys.stdin.isatty(), "Use the host prompt over the authenticated SSH link")
        check_runtime()
        if args.akita:
            probe = runpy.run_path("/usr/local/lib/akita/connector.py")["query_akita"]
            probe()
        connector = platform_display(Path("/"), args.virtual)
        pin = read_pin(sys.stdin.buffer)
        # Atomically reject duplicate requests, including overlapping SSH sessions.
        Path("/run/akita/seat-started").mkdir(mode=0o700)
        configure(connector, args.virtual)
        subprocess.run(["chpasswd"], input=b"handset:" + pin, check=True, timeout=10,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        del pin
        start()
        print("AKITA_PHOSH_STARTED")
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        raise SystemExit(f"Could not start the RAM lab seat. {exc}") from exc


if __name__ == "__main__":
    main()
