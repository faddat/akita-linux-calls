#!/usr/bin/python3 -I
# SPDX-License-Identifier: GPL-2.0-only
"""One owner-initiated Wi-Fi session in the Akita Manjaro RAM lab."""

import argparse
import fcntl
import gzip
import hashlib
from ipaddress import IPv4Address
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time


RELEASE = "7.3.0-rc6-akita-lab2-03014b76-display330-tmu"
WLAN = "wlp1s0"
LAB = "/run/akita"
WORK = LAB + "/mobile-wifi"
UNITS = "/run/systemd/system"
NM = "akita-mobile-wifi.service"
WPA = "akita-mobile-supplicant.service"
FW = "/usr/lib/firmware/updates"
REGDB = {
    "regulatory.db": "7e236caecd939c8ec98be4870bf30422f28ffef2565a38aaaa2d9ddabd0c2641",
    "regulatory.db.p7s": "50332f0db09b8bcc719235ec4985c27377f2cc2f42abb7b5dcf951866c5a888a",
}
MASKED = ("NetworkManager", "wpa_supplicant", "ModemManager", "systemd-networkd",
          "systemd-resolved", "sshd")
MODULES = ("phy_zuma_pcie", "pcie_gs201", "rfkill", "cfg80211", "brcmutil", "brcmfmac", "brcmfmac_wcc")
PLUGIN = "/usr/lib/NetworkManager/1.46.0-2"
PROFILES = ("/etc/NetworkManager/system-connections", "/usr/lib/NetworkManager/system-connections",
            "/run/NetworkManager/system-connections")
CONFIG = f"""[main]
plugins=keyfile
no-auto-default=*
dhcp=internal
dns=default
rc-manager=file
systemd-resolved=false

[keyfile]
path=/etc/NetworkManager/system-connections
unmanaged-devices=interface-name:=usb0;*;except:interface-name:={WLAN}

[connectivity]
enabled=false
uri=
interval=0

[logging]
level=OFF
"""
STATE = """[main]
NetworkingEnabled=true
WirelessEnabled=true
WWANEnabled=false
"""
# No [Install] sections, stock aliases, profile import, autostart or module reload.
SUPPLICANT = f"""[Unit]
Description=Akita owner Wi-Fi supplicant
PartOf={NM}
StopWhenUnneeded=yes

[Service]
Type=dbus
BusName=fi.w1.wpa_supplicant1
ExecStart=/usr/bin/wpa_supplicant -u -qq
StandardOutput=null
StandardError=null
LimitCORE=0
"""
MANAGER = f"""[Unit]
Description=Akita owner Wi-Fi
BindsTo={WPA}
Requisite=phosh.service akita-access.service
PartOf=phosh.service akita-access.service
After={WPA} phosh.service akita-access.service

[Service]
Type=dbus
BusName=org.freedesktop.NetworkManager
TemporaryFileSystem=/etc/NetworkManager/system-connections:mode=0700 /usr/lib/NetworkManager/system-connections:mode=0700
TemporaryFileSystem=/run/NetworkManager:mode=0755 /var/lib/NetworkManager:mode=0700
InaccessiblePaths={PLUGIN}/libnm-device-plugin-bluetooth.so {PLUGIN}/libnm-device-plugin-wwan.so
ExecStartPre=/usr/bin/python3 -IB {WORK}/control.py --unblock
ExecStart=/usr/bin/NetworkManager --no-daemon --config={WORK}/NetworkManager.conf --config-dir={WORK}/empty --system-config-dir={WORK}/empty --intern-config=/var/lib/NetworkManager/NetworkManager-intern.conf --state-file={WORK}/NetworkManager.state
ExecStartPost=/usr/bin/python3 -IB {WORK}/control.py --verify
ExecStopPost=/usr/bin/python3 -IB {WORK}/control.py --retire
TimeoutStartSec=60
TimeoutStopSec=45
StandardOutput=null
StandardError=null
LimitCORE=0
"""


class Refused(Exception):
    """An operator-safe diagnostic, never raw command output."""


def require(ok, message):
    if not ok:
        raise Refused(message)


def command(*argv, timeout=8):
    try:
        result = subprocess.run(["/usr/bin/" + argv[0], *argv[1:]], check=True, timeout=timeout,
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"}, text=True)
    except (OSError, subprocess.SubprocessError, UnicodeError):
        raise Refused(f"{argv[0]} check or action failed") from None
    return result.stdout.strip()


class Session:
    def __init__(self, root=Path("/"), run=command):
        self.root, self.run = root, run

    def path(self, absolute):
        return self.root / absolute.lstrip("/")

    def text(self, path):
        return self.path(path).read_text().strip()

    def state(self, unit):
        return self.run("systemctl", "show", unit, "-p", "ActiveState", "--value")

    def board(self):
        require(os.geteuid() == 0 and os.uname().machine == "aarch64"
                and os.uname().release == RELEASE, "Expected the Akita display RAM kernel as root")
        require(self.path("/proc/device-tree/compatible").read_bytes().rstrip(b"\0").split(b"\0")
                == [b"google,zuma-akita", b"google,zuma"]
                and "akita.lab=virt" not in self.text("/proc/cmdline").split()
                and self.text(LAB + "/transport") == "akita usb0 169.254.42.1",
                "Expected one physical Akita USB lab")
        require(self.text("/proc/1/comm") == "systemd"
                and re.search(r'^ID="?manjaro-arm"?$', self.text("/etc/os-release"), re.M),
                "Expected Manjaro ARM with systemd")
        for mount, kind, option in (("/", "overlay", "upperdir=/run/akita/upper"),
                                    ("/run", "tmpfs", None), (LAB + "/lower", "squashfs", "ro")):
            require(self.run("findmnt", "-n", "-o", "FSTYPE", "--mountpoint", mount) == kind
                    and (not option or option in self.run("findmnt", "-n", "-o", "OPTIONS",
                                                          "--mountpoint", mount).split(",")),
                    "Expected a verified volatile RAM root")
        require(all(re.fullmatch(r"(?:loop|ram|zram)[0-9]+", p.name)
                    for p in self.path("/sys/block").iterdir()), "Unexpected storage")
        with gzip.open(self.path("/proc/config.gz"), "rt") as stream:
            config = set(stream.read().splitlines())
        require({"# CONFIG_SCSI_UFSHCD is not set", "# CONFIG_PHY_SAMSUNG_UFS is not set",
                 "# CONFIG_PCIE_GS201_CP is not set", "CONFIG_CFG80211_REQUIRE_SIGNED_REGDB=y",
                 "CONFIG_CFG80211_USE_KERNEL_REGDB_KEYS=y", "CONFIG_USB_CONFIGFS_NCM=y"} <= config,
                "Unexpected storage, modem or wireless configuration")

    def ncm(self, *, fresh=False):
        require(self.state("akita-access.service") == "active"
                and self.text("/sys/class/net/usb0/carrier") == "1"
                and self.text("/sys/class/net/usb0/operstate") == "up", "USB link unavailable")
        addr = self.run("ip", "-o", "-4", "addr", "show", "dev", "usb0").splitlines()
        require(len(addr) == 1 and "169.254.42.1/16" in addr[0].split(), "USB address changed")
        for family in ("-4", "-6"):
            routes = self.run("ip", family, "route", "show", "table", "all", "default")
            require(not routes or (not fresh and all(f" dev {WLAN} " in " " + r + " "
                                                     for r in routes.splitlines())),
                    "Unexpected default route")

    def seat(self):
        marker = self.path(LAB + "/seat-started")
        status = self.run("passwd", "-S", "handset").split()
        require(marker.is_dir() and not marker.is_symlink() and self.run("id", "-u", "handset") == "1000"
                and status[:2] == ["handset", "P"] and self.state("phosh.service") == "active",
                "Claim the PIN-protected Phosh seat first")
        session = self.run("loginctl", "show-user", "handset", "-p", "Display", "--value")
        require(re.fullmatch(r"[a-z0-9]+", session)
                and self.run("loginctl", "show-session", session, "-p", "Name", "--value") == "handset"
                and self.run("loginctl", "show-session", session, "-p", "Active", "--value") == "yes",
                "Expected the active handset session")

    def firmware(self):
        names = [f"brcm/brcmfmac4383-pcie.google,zuma-akita.{ext}"
                 for ext in ("bin", "txt", "clm_blob", "txcap_blob")]
        for name in [*names, *REGDB]:
            data = []
            for prefix in ("", LAB + "/lower"):
                path = self.path(prefix + FW + "/" + name)
                require(path.is_file() and path.resolve() == path and 0 < path.stat().st_size <= 16 * 1024**2,
                        "Missing or invalid owner firmware or regulatory files")
                data.append(hashlib.sha256(path.read_bytes()).hexdigest())
            require(data[0] == data[1] and (name not in REGDB or data[0] == REGDB[name]),
                    "Changed firmware or unrecognized regulatory database")
        require(not self.path(FW + "/" + RELEASE).exists()
                and not self.text("/sys/module/firmware_class/parameters/path"),
                "Unexpected firmware override")

    def isolation(self):
        for name in MASKED:
            mask = self.path("/etc/systemd/system/" + name + ".service")
            require(mask.is_symlink() and os.readlink(mask) == "/dev/null"
                    and self.state(name + ".service") == "inactive", "Stock service mask or state changed")
        require(not any(self.path("/sys/module/" + m).exists()
                        for m in ("hci_uart", "btbcm", "btusb", "pcie_gs201_cp", "exynos_modem_if"))
                and not list(self.path("/sys/class/bluetooth").glob("hci*")), "Unexpected radio")
        require(not self.run("systemctl", "list-units", "--no-legend", "--state=active,activating",
                             "iwd*", "connman*", "dhcpcd*", "wpa_supplicant@*", "wpa_supplicant-*",
                             "bluetooth.service"), "Another network manager or radio is active")
        for path in PROFILES:
            p = self.path(path)
            require(not p.is_symlink() and (not p.exists() or not any(p.iterdir())),
                    "Expected no saved network profiles")

    def station(self, *, cleanup=False):
        devices = [p for p in self.path("/sys/bus/pci/devices").iterdir()
                   if (p / "vendor").read_text().strip() == "0x14e4"
                   and (p / "device").read_text().strip() == "0x4449"]
        require(len(devices) == 1, "Expected exactly one BCM4383")
        dev = devices[0].resolve(strict=True)
        nic = self.path("/sys/class/net/" + WLAN)
        require("13120000.pcie" in dev.parts and (dev / "class").read_text().strip() == "0x028000"
                and (dev / "driver").resolve(strict=True).name == "brcmfmac"
                and (nic / "device").resolve(strict=True) == dev
                and (dev / "net" / WLAN).resolve(strict=True) == nic.resolve(strict=True)
                and all(self.path("/sys/module/" + m).is_dir() for m in MODULES),
                "Wrong PCIe device, driver or interface")
        # A new, unrelated radio must prevent activation, but must not keep
        # cleanup from blocking our own unambiguously identified station.
        radios = list(self.path("/sys/class/rfkill").glob("rfkill*"))
        require(cleanup or len(radios) == 1, "Expected one radio")
        phy = (nic / "phy80211").resolve(strict=True)
        matches = [r for r in radios if re.fullmatch(r"rfkill[0-9]+", r.name)
                   and (r / "device").resolve() == phy and (r / "type").read_text().strip() == "wlan"]
        require(len(matches) == 1, "Wireless switch does not match the station")
        return matches[0]

    def blocked(self, *, cleanup=False):
        radio = self.station(cleanup=cleanup)
        require((radio / "soft").read_text().strip() == "1" and (radio / "hard").read_text().strip() == "0"
                and not int(self.text("/sys/class/net/" + WLAN + "/flags"), 0) & 1,
                "Expected an administratively down, software-blocked station")

    def check(self):
        self.board()
        ssh = os.environ.get("SSH_CONNECTION", "").split()
        require(len(ssh) == 4 and ssh[2:] == ["169.254.42.1", "2223"] and ssh[1].isdigit()
                and IPv4Address(ssh[0]).is_link_local and ssh[0] != ssh[2]
                and "usb0" in self.run("ip", "-4", "route", "get", ssh[0]).split(),
                "Use the pinned Akita NCM admin connection")
        self.ncm(fresh=True)
        self.seat()
        self.firmware()
        self.isolation()
        require(self.run("pacman", "-Q", "networkmanager", "wpa_supplicant").splitlines()
                == ["networkmanager 1.46.0-2", "wpa_supplicant 2:2.10-8"],
                "Unreviewed network package versions")
        require(self.path("/usr/share/applications/org.gnome.Settings.desktop").is_file(),
                "Expected the apps image with Settings")
        require(self.text("/proc/sys/kernel/modules_disabled") == "0", "Module loading is unavailable")
        for unit in (NM, WPA):
            require(self.run("systemctl", "show", unit, "-p", "LoadState", "--value") == "not-found",
                    "Temporary unit already exists")
        require(not os.path.lexists(self.path(WORK)), "Use --stop before another session")
        resolver = self.path("/etc/resolv.conf")
        require(resolver.is_file() and resolver.resolve() == resolver and not resolver.stat().st_size,
                "Expected an empty volatile resolver")
        net = {p.name for p in self.path("/sys/class/net").iterdir()}
        if net == {"lo", "usb0", WLAN}:
            self.blocked()
        else:
            require(net == {"lo", "usb0"} and not any(self.path("/sys/module/" + m).exists() for m in MODULES)
                    and not list(self.path("/sys/class/rfkill").glob("rfkill*")),
                    "Expected a fresh radio stack or the known blocked station")
        return WLAN in net

    def load(self):
        self.run("modprobe", "rfkill", "default_state=0")
        require(self.text("/sys/module/rfkill/parameters/default_state") == "0", "Unsafe rfkill default")
        for module in ("phy_zuma_pcie", "pcie_gs201", "brcmfmac"):
            self.run("modprobe", module, timeout=20)
        for _ in range(60):
            try:
                self.blocked()
                return
            except (OSError, Refused):
                time.sleep(0.25)
        raise Refused("No confirmed blocked station after driver loading")

    def owned(self):
        directory = self.path(WORK)
        require(directory.is_dir() and directory.resolve() == directory
                and directory.stat().st_uid == 0 and directory.stat().st_mode & 0o077 == 0,
                "No private session to stop")
        for unit, content in ((NM, MANAGER), (WPA, SUPPLICANT)):
            path = self.path(UNITS + "/" + unit)
            require(path.is_file() and path.resolve() == path and path.read_text() == content,
                    "Unexpected temporary unit")

    def unblock(self):
        self.path(WORK + "/armed").unlink()  # one explicit request, never a service restart
        self.board()
        self.seat()
        self.firmware()
        self.ncm(fresh=True)
        self.isolation()
        self.blocked()
        self.run("rfkill", "unblock", self.station().name.removeprefix("rfkill"))

    def verify(self):
        self.ncm()
        self.isolation()
        require(self.state(WPA) == "active", "No private supplicant")
        require(self.run("nmcli", "-g", "GENERAL.STATE", "device", "show", "usb0").split()[:1] == ["10"]
                and not self.run("nmcli", "-g", "IP4.DNS,IP6.DNS", "device", "show", "usb0"),
                "USB is managed or has unexpected DNS")
        require(self.run("nmcli", "-g", "GENERAL.TYPE", "device", "show", WLAN) == "wifi",
                "Expected the NetworkManager wireless device")
        state = self.run("nmcli", "-g", "GENERAL.STATE", "device", "show", WLAN).split()[:1]
        require(state and state[0] in {"30", "40", "50", "60", "70", "80", "90", "100"}
                and (self.station() / "soft").read_text().strip() == "0", "Station unavailable")
        return state == ["100"]

    def ready(self):
        for _ in range(30):
            try:
                return self.verify()
            except Refused:
                time.sleep(0.4)
        raise Refused("Wi-Fi management did not pass its startup checks")

    def retire(self):
        # ExecStopPost also runs after a failed start. Never target another interface,
        # a whole radio class or another manager, even if a device disappeared.
        errors = []
        try:
            radio = self.station(cleanup=True)
        except (OSError, Refused):
            radio = None
            if self.path("/sys/class/net/" + WLAN).exists() or list(self.path("/sys/class/rfkill").glob("rfkill*")):
                errors.append("radio identity")
        if radio:
            for args in (("rfkill", "block", radio.name.removeprefix("rfkill")),
                         ("ip", "link", "set", "dev", WLAN, "down"),
                         ("ip", "-4", "addr", "flush", "dev", WLAN),
                         ("ip", "-6", "addr", "flush", "dev", WLAN),
                         ("ip", "-4", "route", "flush", "dev", WLAN),
                         ("ip", "-6", "route", "flush", "dev", WLAN)):
                try:
                    self.run(*args)
                except Refused:
                    errors.append(args[0])
            try:
                self.blocked(cleanup=True)
                require(not self.run("ip", "-o", "addr", "show", "dev", WLAN), "Address retained")
            except (OSError, Refused):
                errors.append("radio block")
        resolver = self.path("/etc/resolv.conf")
        if resolver.is_symlink() or not resolver.is_file():
            errors.append("resolver type")
        elif resolver.stat().st_size:
            with resolver.open("r+b") as stream:
                if stream.readline(256).startswith(b"# Generated by NetworkManager"):
                    stream.truncate(0)
                else:
                    errors.append("unexpected resolver content")
        require(not errors, "Incomplete Wi-Fi cleanup. Check " + ", ".join(errors))

    def stop(self):
        self.owned()
        # Stop by our private unit names only. In particular, do not unmask or
        # restart distro units and do not issue global nmcli/rfkill commands.
        try:
            self.run("systemctl", "stop", NM, WPA, timeout=65)
        finally:
            self.retire()
        for unit in (NM, WPA):
            require(self.state(unit) in ("inactive", "failed"), "A temporary service is still running")
        self.isolation()
        for unit in (NM, WPA):
            self.path(UNITS + "/" + unit).unlink()
        self.run("systemctl", "daemon-reload")
        for name in ("armed", "NetworkManager.conf", "NetworkManager.state", "control.py"):
            self.path(WORK + "/" + name).unlink(missing_ok=True)
        self.path(WORK + "/empty").rmdir()
        self.path(WORK).rmdir()
        self.ncm(fresh=True)

    def enable(self):
        loaded = self.check()
        work = self.path(WORK)
        work.mkdir(mode=0o700)
        created = []
        try:
            (work / "empty").mkdir(mode=0o700)
            for path, data in ((work / "control.py", Path(__file__).read_bytes()),
                               (work / "NetworkManager.conf", CONFIG.encode()),
                               (work / "NetworkManager.state", STATE.encode()),
                               (work / "armed", b""),
                               (self.path(UNITS + "/" + WPA), SUPPLICANT.encode()),
                               (self.path(UNITS + "/" + NM), MANAGER.encode())):
                with path.open("xb") as stream:
                    created.append(path)
                    stream.write(data)
                    os.fchmod(stream.fileno(), 0o644 if path.parent == self.path(UNITS) else 0o600)
        except BaseException:
            for path in reversed(created):
                path.unlink(missing_ok=True)
            if (work / "empty").is_dir():
                (work / "empty").rmdir()
            work.rmdir()
            raise
        try:
            self.run("systemctl", "daemon-reload")
            if not loaded:
                self.load()
            self.ncm(fresh=True)
            self.blocked()
            self.run("systemctl", "start", NM, timeout=115)
            require(self.state(NM) == "active", "No private manager")
            self.verify()
        except BaseException:
            self.stop()
            raise

    def perform(self, action):
        if action in ("unblock", "verify", "retire"):
            require(os.geteuid() == 0 and re.fullmatch("[0-9a-f]{32}", os.environ.get("INVOCATION_ID", ""))
                    and re.search(r"^0::/system\.slice/akita-mobile-wifi\.service(?:/\.control)?$",
                                  self.text("/proc/self/cgroup"), re.M),
                    "Internal service action only")
            self.owned()
            {"unblock": self.unblock, "verify": self.ready, "retire": self.retire}[action]()
            return
        if action not in ("check", "enable"):
            self.board()
        fd = os.open(self.path(LAB), os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if action == "check":
                self.check()
                print("AKITA_WIFI_ELIGIBLE")
            elif action == "enable":
                self.enable()
                print("AKITA_WIFI_ENABLED")
            elif action == "status":
                self.owned()
                require(self.state(NM) == "active", "Wi-Fi service inactive. Run --stop")
                print("AKITA_WIFI_CONNECTED" if self.verify() else "AKITA_WIFI_ENABLED")
            elif action == "stop":
                self.stop()
                print("AKITA_WIFI_STOPPED")
        finally:
            os.close(fd)


def interrupted(_signum, _frame):
    raise Refused("Interrupted")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    choice = parser.add_mutually_exclusive_group()
    for name in ("check", "enable", "status", "stop", "unblock", "verify", "retire"):
        choice.add_argument("--" + name, action="store_const", dest="action", const=name,
                            help=argparse.SUPPRESS if name in ("unblock", "verify", "retire") else None)
    args = parser.parse_args()
    os.umask(0o077)
    if args.action == "enable":
        for sig in (signal.SIGHUP, signal.SIGTERM, signal.SIGINT):
            signal.signal(sig, interrupted)
    try:
        Session().perform(args.action or "check")
    except Refused as exc:
        sys.exit(f"Akita Wi-Fi request failed. {exc}")
    except (OSError, ValueError, EOFError):
        sys.exit("Akita Wi-Fi could not verify the RAM lab. Check --status and use --stop if needed.")


if __name__ == "__main__":
    main()
