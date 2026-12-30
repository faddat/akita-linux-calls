#!/usr/bin/python3 -IB
# SPDX-License-Identifier: GPL-2.0-only
"""One local control request or a private NetworkManager lifecycle hook."""
import fcntl
import gzip
import hashlib
from importlib.util import module_from_spec, spec_from_file_location
import os
from pathlib import Path
import re
import signal
import socket
import struct
import sys
import time


# The compact builder installs the unchanged mobile helper next to this file.
# Load only that helper. The SSH session and CLI of the full image stay separate.
spec = spec_from_file_location("mobile", Path(__file__).with_name("akita_wifi.py"))
mobile = module_from_spec(spec)
spec.loader.exec_module(mobile)
require, Refused = mobile.require, mobile.Refused
WLAN = mobile.WLAN
SOCKET = "/run/akita-wlan.sock"
NM = "akita-wlan-manager.service"
WPA = "akita-wlan-supplicant.service"
ARMED = "/run/akita/wlan-armed"
OWNED = "/run/akita/wlan-owned"
WORK = "/run/akita-wlan"
COMMANDS = {b"STATUS\n", b"ENABLE\n", b"STOP\n"}
INACTIVE = {"inactive", "failed"}


def request(sock):
    require(sock.family == socket.AF_UNIX and sock.type == socket.SOCK_STREAM
            and sock.getsockname() == SOCKET, "Unexpected socket")
    pid, uid, gid = struct.unpack("iII", sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
    require(pid > 1 and uid == gid == 1000, "Unexpected peer")
    # Require a write half-close. Never act on the prefix of a longer message.
    end = time.monotonic() + 2
    data = b""
    while len(data) < 8:
        sock.settimeout(max(0, end - time.monotonic()))
        part = sock.recv(8 - len(data))
        if not part:
            break
        data += part
    require(data in COMMANDS, "Invalid command")
    return data


class Compact(mobile.Session):
    def board(self):
        require(os.geteuid() == 0 and os.uname().machine == "aarch64"
                and os.uname().release == mobile.RELEASE, "Wrong kernel or user")
        for name, value in (("/run/akita/boot-source", b"embedded\n"), ("/run/akita/model", b"akita\n"),
                            ("/etc/akita-compact-mode", b"akita\n")):
            p = self.path(name)
            require(p.is_file() and p.resolve() == p and p.read_bytes() == value, "Wrong compact profile")
        mode = self.path("/etc/akita-compact-mode").stat()
        require(mode.st_uid == mode.st_gid == 0 and mode.st_mode & 0o7777 == 0o444
                and self.path("/proc/device-tree/compatible").read_bytes() == b"google,zuma-akita\0google,zuma\0"
                and not any(s.startswith(("akita.lab", "akita.panel", "akita.peer")) or s == "--"
                            for s in self.text("/proc/cmdline").split()), "Unexpected board or flags")
        require(self.text("/proc/1/comm") == "systemd"
                and re.search(r'^ID="?manjaro-arm"?$', self.text("/etc/os-release"), re.M),
                "Expected Manjaro ARM")
        mounts = [row.split() for row in self.text("/proc/self/mounts").splitlines()]
        for point, kind, options in (("/", "overlay", {"upperdir=/run/akita/upper", "lowerdir=/run/akita/lower"}),
                                     ("/run", "tmpfs", {"rw"}), ("/run/akita/lower", "squashfs", {"ro"})):
            found = [row for row in mounts if row[1] == point]
            require(len(found) == 1 and found[0][2] == kind and options <= set(found[0][3].split(",")),
                    "Unexpected root mounts")
        require(all(re.fullmatch(r"(?:loop|ram|zram)[0-9]+", p.name)
                    for p in self.path("/sys/block").iterdir()), "Unexpected storage")
        with gzip.open(self.path("/proc/config.gz"), "rt") as stream:
            config = set(stream.read().splitlines())
        require({"# CONFIG_SCSI_UFSHCD is not set", "# CONFIG_PHY_SAMSUNG_UFS is not set",
                 "# CONFIG_PCIE_GS201_CP is not set", "CONFIG_CFG80211_REQUIRE_SIGNED_REGDB=y",
                 "CONFIG_CFG80211_USE_KERNEL_REGDB_KEYS=y", "CONFIG_USB_CONFIGFS_NCM=y"} <= config
                and not any(s.startswith(("CONFIG_SCSI_UFS", "CONFIG_PHY_SAMSUNG_UFS=",
                                          "CONFIG_PCIE_GS201_CP=", "CONFIG_EXYNOS_MODEM_IF=")) for s in config),
                "Storage, modem or wireless configuration")

    def seat(self, *, enabling=False):
        ready = self.path("/run/akita/seat-ready")
        st = ready.stat()
        require(ready.is_dir() and ready.resolve() == ready and st.st_uid == st.st_gid == 0
                and st.st_mode & 0o7777 == 0o700, "Incomplete local setup")
        super().seat()
        if enabling:
            # A positive lock hint forbids activation. A negative hint cannot
            # prove that the person has unlocked the screen.
            sid = self.run("loginctl", "show-user", "handset", "-p", "Display", "--value")
            require(re.fullmatch("[a-z0-9]+", sid)
                    and self.run("loginctl", "show-session", sid, "-p", "LockedHint", "--value") == "no",
                    "Seat locked")

    def firmware(self):
        super().firmware()
        names = [f"brcm/brcmfmac4383-pcie.google,zuma-akita.{ext}"
                 for ext in ("bin", "txt", "clm_blob", "txcap_blob")] + list(mobile.REGDB)
        directory = self.path(mobile.FW)
        expected = "".join(f"{hashlib.sha256((directory / name).read_bytes()).hexdigest()}  {name}\n"
                           for name in sorted(names)).encode("ascii")
        for prefix in ("", "/run/akita/lower"):
            manifest = self.path(prefix + mobile.FW + "/MANIFEST.sha256")
            require(manifest.resolve() == manifest and manifest.is_file()
                    and manifest.stat().st_size == len(expected) and manifest.read_bytes() == expected,
                    "Unexpected firmware manifest")

    def links(self, *, fresh):
        interfaces = {p.name for p in self.path("/sys/class/net").iterdir()}
        require("lo" in interfaces and interfaces <= {"lo", "usb0", WLAN}, "Unexpected network")
        if "usb0" in interfaces:
            addresses = self.run("ip", "-o", "addr", "show", "dev", "usb0").splitlines()
            require(len(addresses) == 1 and "169.254.42.1/16" in addresses[0].split(), "Unexpected USB address")
        for family in ("-4", "-6"):
            routes = self.run("ip", family, "route", "show", "table", "all", "default")
            require(not routes or (not fresh and all(re.findall(r"\bdev (\S+)", line) == [WLAN]
                                                     for line in routes.splitlines())), "Unexpected route")
        return interfaces

    def off(self):
        self.isolation()
        interfaces = self.links(fresh=True)
        resolver = self.path("/etc/resolv.conf")
        require(resolver.resolve() == resolver and resolver.is_file() and resolver.stat().st_size == 0,
                "Unexpected resolver")
        require(not os.path.lexists(self.path(OWNED)), "Cleanup required")
        if WLAN in interfaces:
            self.blocked()
        else:
            require(not list(self.path("/sys/class/rfkill").glob("rfkill*"))
                    and not any(self.path("/sys/module/" + m).exists() for m in mobile.MODULES),
                    "Unexpected driver or radio")
        return WLAN in interfaces

    def check(self):
        self.firmware()
        plugin = self.path(mobile.PLUGIN) / "libnm-device-plugin-wifi.so"
        require(plugin.is_file() and plugin.resolve() == plugin and list(plugin.parent.iterdir()) == [plugin],
                "Expected only the reviewed Wi-Fi plugin")
        require(self.text("/proc/sys/kernel/modules_disabled") == "0", "Modules unavailable")
        return self.off()

    def prepare(self):
        # The socket worker creates this once, only after a guarded ENABLE.
        self.path(ARMED).unlink()
        self.board()
        self.seat(enabling=True)
        require(self.check() and self.state(WPA) == "active", "Expected the blocked station")
        work = self.path(WORK)
        (work / "empty").mkdir(mode=0o700)
        for name, data in (("NetworkManager.conf", mobile.CONFIG), ("NetworkManager.state", mobile.STATE)):
            with (work / name).open("x", encoding="ascii") as stream:
                stream.write(data)
        self.path(OWNED).touch(mode=0o600, exist_ok=False)
        self.run("rfkill", "unblock", self.station().name.removeprefix("rfkill"))

    def verify(self):
        self.isolation()
        require(self.path(OWNED).is_file() and self.state(WPA) == "active", "Missing session")
        if "usb0" in self.links(fresh=False):
            require(self.run("nmcli", "-g", "GENERAL.STATE", "device", "show", "usb0").split()[:1] == ["10"]
                    and not self.run("nmcli", "-g", "IP4.DNS,IP6.DNS", "device", "show", "usb0"),
                    "USB managed or assigned DNS")
        require(self.run("nmcli", "-g", "GENERAL.TYPE", "device", "show", WLAN) == "wifi",
                "Expected the Wi-Fi station")
        state = self.run("nmcli", "-g", "GENERAL.STATE", "device", "show", WLAN).split()
        require(state and state[0] in {"30", "40", "50", "60", "70", "80", "90", "100", "110", "120"}
                and (self.station() / "soft").read_text().strip() == "0", "Station unavailable")
        return state[0] == "100"

    def retire(self):
        # The hook also runs on expiration, supplicant failure and Phosh exit.
        # Teardown must still work with a locked or already closed seat.
        if self.path(OWNED).is_file():
            super().retire()
            self.path(OWNED).unlink(missing_ok=True)

    def stop(self):
        self.path(ARMED).unlink(missing_ok=True)
        try:
            self.run("systemctl", "stop", NM, WPA, timeout=40)
            require(all(self.state(unit) in INACTIVE for unit in (NM, WPA)), "Service still active")
        except BaseException:
            # Block immediately, but retain ownership while the manager may
            # still be running. Its final hook or another STOP can retry.
            if self.path(OWNED).is_file():
                super().retire()
            raise
        self.retire()
        self.off()

    def perform(self, action):
        self.board()
        self.seat(enabling=action == b"ENABLE\n")
        if action == b"STOP\n":
            self.stop()
            return b"OFF\n"
        if self.state(NM) == "active":
            try:
                return b"CONNECTED\n" if self.verify() else b"ON\n"
            except BaseException:
                # Fail closed on a changed radio, USB policy or route.
                self.stop()
                raise
        require(all(self.state(unit) in INACTIVE for unit in (NM, WPA))
                and not os.path.lexists(self.path(ARMED)), "Session busy")
        if action == b"STATUS\n":
            self.off()
            return b"OFF\n"
        require(action == b"ENABLE\n", "Unknown action")
        loaded = self.check()
        try:
            if not loaded:
                # Mark even the initial probe so that an unexpected unblocked
                # device is reblocked if the load fails partway through.
                self.path(OWNED).touch(mode=0o600, exist_ok=False)
                self.load()
                self.path(OWNED).unlink()
            self.blocked()
            self.path(ARMED).touch(mode=0o600, exist_ok=False)
            self.run("systemctl", "start", NM, timeout=65)
            require(self.state(NM) == "active", "Manager unavailable")
            return b"CONNECTED\n" if self.verify() else b"ON\n"
        except BaseException:
            self.stop()
            raise

    def serve(self, sock):
        action = request(sock)
        fd = os.open(self.path("/run/akita"), os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            result = self.perform(action)
            try:
                sock.sendall(result)
            except BaseException:
                if action == b"ENABLE\n":
                    self.stop()
                raise
        finally:
            os.close(fd)

    def hook(self, name):
        require(os.geteuid() == 0 and re.fullmatch("[0-9a-f]{32}", os.environ.get("INVOCATION_ID", ""))
                and re.search(r"^0::/system\.slice/akita-wlan-manager\.service(?:/\.control)?$",
                              self.text("/proc/self/cgroup"), re.M), "Manager hook only")
        {"--prepare": self.prepare, "--verify": self.ready, "--retire": self.retire}[name]()


def main():
    os.umask(0o077)
    session = Compact()
    if len(sys.argv) != 1:
        if sys.argv[1:] not in (["--prepare"], ["--verify"], ["--retire"]):
            return 2
        session.hook(sys.argv[1])
        return 0
    for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(sig, mobile.interrupted)
    with socket.socket(fileno=0) as sock:
        try:
            session.serve(sock)
        except (Refused, OSError, ValueError, EOFError, struct.error):
            try:
                sock.sendall(b"ERROR\n")
            except OSError:
                return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
