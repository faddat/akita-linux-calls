# SPDX-License-Identifier: GPL-2.0-only
"""Stage the optional, owner-only Wi-Fi files in an offline Akita compact root.

Called after compact/stage.py configures a fresh root in the private ARM builder.
The source tree and package database must be the trusted, quiescent Manjaro stage.
No package install hooks, daemons, module probes or network requests are run here.
"""
from contextlib import ExitStack
from hashlib import sha256
import os
from pathlib import Path
import runpy
import stat
import subprocess


HERE = Path(__file__).resolve().parent
NATIVE = HERE.parents[1]
SELECT = runpy.run_path(str(HERE.parent / "select_root.py"))
FW = runpy.run_path(str(NATIVE / "firmware.py"))
READ = runpy.run_path(str(NATIVE / "stage-iroh.py"))["read_file"]
MODULES = SELECT["MODULES"]
LIB = "usr/local/lib/akita/compact/wlan"
UNIT = "etc/systemd/system"
DESKTOP = "org.manjaro.MobileWifi.desktop"
UNITS = ("akita-wlan.socket", "akita-wlan@.service", "akita-wlan-manager.service",
         "akita-wlan-supplicant.service")
FW_DIR = "usr/lib/firmware/updates"
FW_NAMES = (*FW["WIFI"], "regulatory.db", "regulatory.db.p7s")
MANIFEST = FW_DIR + "/MANIFEST.sha256"
VERSIONS = {"networkmanager": "1.46.0-2", "wpa_supplicant": "2:2.10-8"}
BINS = ("usr/bin/NetworkManager", "usr/bin/wpa_supplicant", "usr/bin/rfkill", "usr/bin/nmcli")
PLUGIN = f"usr/lib/NetworkManager/{VERSIONS['networkmanager']}/libnm-device-plugin-wifi.so"
SONAMES = {
    "libndp.so.0": "libndp.so.0.2.0",
    "libcurl.so.4": "libcurl.so.4.8.0",
    "libnghttp3.so.9": "libnghttp3.so.9.2.0",
    "libssh2.so.1": "libssh2.so.1.0.1",
    "libnl-3.so.200": "libnl-3.so.200.26.0",
    "libnl-genl-3.so.200": "libnl-genl-3.so.200.26.0",
    "libnl-route-3.so.200": "libnl-route-3.so.200.26.0",
    "libpcsclite.so.1": "libpcsclite.so.1.0.0",
}
DATA = (
    "usr/lib/girepository-1.0/NM-1.0.typelib",
    "usr/share/dbus-1/system.d/org.freedesktop.NetworkManager.conf",
    "usr/share/dbus-1/system.d/wpa_supplicant.conf",
    "usr/share/polkit-1/actions/org.freedesktop.NetworkManager.policy",
    # net_id supplies the PCI path used by net_setup_link and 99-default.link.
    "usr/lib/udev/rules.d/75-net-description.rules",
    "usr/lib/udev/rules.d/80-net-setup-link.rules",
    "usr/lib/systemd/network/99-default.link",
)
BRCM = "drivers/net/wireless/broadcom/brcm80211"
DRIVERS = (
    "drivers/phy/samsung/phy-zuma-pcie.ko",
    "drivers/pci/controller/dwc/pcie-gs201.ko",
    BRCM + "/brcmutil/brcmutil.ko",
    BRCM + "/brcmfmac/brcmfmac.ko",
    BRCM + "/brcmfmac/wcc/brcmfmac-wcc.ko",
    "net/rfkill/rfkill.ko",
    "net/wireless/cfg80211.ko",
)
MASKS = (
    UNIT + "/systemd-rfkill.service", UNIT + "/systemd-rfkill.socket",
    "etc/systemd/user/org.gnome.SettingsDaemon.Rfkill.service",
    "etc/systemd/user/app-org.gnome.SettingsDaemon.Rfkill@autostart.service",
)
LINKS = {
    **{"usr/lib/" + link: target for link, target in SONAMES.items()},
    **{name: "/dev/null" for name in MASKS},
    UNIT + "/sockets.target.wants/akita-wlan.socket": "../akita-wlan.socket",
}
# Keep the original akita-lab.conf with its PCIe, brcmfmac and Bluetooth
# blacklists. Leave the core driver's own WCC helper request alone.
MODPROBE = b"""options rfkill default_state=0
blacklist rfkill
blacklist cfg80211
blacklist brcmutil
"""
# Preserve the optional NCM gadget's kernel name and random address. Use the
# default predictable PCI naming policy only for the other interfaces.
USB_LINK = b"""[Match]
OriginalName=usb0

[Link]
NamePolicy=keep kernel
MACAddressPolicy=none
"""
POLKIT = b"""polkit.addRule(function(action, subject) {
    if (action.id.indexOf("org.freedesktop.NetworkManager.") !== 0)
        return polkit.Result.NOT_HANDLED;
    if (subject.user === "handset" && subject.active && subject.local &&
        ["org.freedesktop.NetworkManager.settings.modify.own",
         "org.freedesktop.NetworkManager.network-control",
         "org.freedesktop.NetworkManager.wifi.scan"].indexOf(action.id) !== -1)
        return polkit.Result.YES;
    return polkit.Result.NO;
});
"""


def references() -> dict[str, Path | bytes]:
    """Public source and generated file contents, separate from the private stage."""
    return {
        **{LIB + "/" + f: HERE / f for f in (
            "control.py", "panel.py", "client.py", "org.manjaro.MobileWifi.svg")},
        LIB + "/akita_wifi.py": NATIVE.parent / "wifi/mobile/akita_wifi.py",
        "usr/share/applications/" + DESKTOP: HERE / DESKTOP,
        **{UNIT + "/" + name: HERE / name for name in UNITS},
        "etc/modprobe.d/akita-wlan.conf": MODPROBE,
        "usr/lib/systemd/network/10-akita-usb.link": USB_LINK,
        "usr/share/polkit-1/rules.d/00-akita-wlan.rules": POLKIT,
    }


def additions() -> dict[str, int | str]:
    """Exact relative leaves mapped to regular file modes or literal link text."""
    return {
        **{p: 0o755 for p in (*BINS, PLUGIN)},
        **{"usr/lib/" + filename: 0o755 for filename in SONAMES.values()},
        **{p: 0o644 for p in DATA},
        **{MODULES + "/kernel/" + p: 0o644 for p in DRIVERS},
        **{p: 0o644 for p in references()},
        **{FW_DIR + "/" + p: 0o600 for p in FW_NAMES},
        MANIFEST: 0o600,
        **LINKS,
    }


def directories() -> set[str]:
    """Only the new directories. The base selector pins all other parents."""
    parents = {str(p) for name in additions() for p in Path(name).parents}
    return parents - set(SELECT["manifest"]()) - {".", str(Path(LIB).parent)}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def check_layout(root, source):
    require(os.geteuid() == 0 and os.uname().sysname == "Linux" and os.uname().machine == "aarch64",
            "Use the offline ARM64 Linux root builder")
    require(root != source and source not in root.parents and root not in source.parents,
            "Use separate source and destination roots")
    require(root.parent.stat().st_uid == 0 and stat.S_IMODE(root.parent.stat().st_mode) == 0o700,
            "Expected a private root staging parent")
    directories_to_add = directories()
    planned = additions()
    parents = {str(p) for name in planned for p in Path(name).parents}
    for name in parents - directories_to_add:
        path = root / name
        require(path.resolve(strict=True) == path and path.is_dir() and path.stat().st_uid == 0
                and not path.stat().st_mode & 0o022, "Unsafe compact parent directory")
    for name in planned.keys() | directories_to_add:
        require(not os.path.lexists(root / name), f"Expected a new Wi-Fi path at {name}")
    for name in ("etc/NetworkManager", "run/NetworkManager", "var/lib/NetworkManager"):
        require(not os.path.lexists(root / name), "Unexpected NetworkManager state")
    marker = root / "etc/akita-compact-mode"
    require(READ(marker, 32) == b"akita\n" and stat.S_IMODE(marker.stat().st_mode) == 0o444,
            "Expected the Akita profile")
    for mask in SELECT["MASKS"]:
        require((root / mask).is_symlink() and os.readlink(root / mask) == "/dev/null",
                "Missing compact service mask")
    blacklists = READ(root / "etc/modprobe.d/akita-lab.conf", 4096).splitlines()
    for module in (b"pcie_gs201", b"brcmfmac", b"phy_zuma_pcie", b"hci_uart", b"btbcm"):
        require(b"blacklist " + module in blacklists, "Missing lab module blacklist")
    dns = (root / "etc/resolv.conf").lstat()
    require(stat.S_ISREG(dns.st_mode) and dns.st_size == 0 and dns.st_nlink == 1,
            "Expected a fresh resolver file")
    for name in ("etc/passwd", "etc/group"):
        records = [line.split(b":") for line in READ(root / name, 1 << 20).splitlines()]
        require(all(len(row) == (4 if name == "etc/group" else 7) for row in records),
                "Malformed handset account database")
        handset = [r for r in records if r[0] == b"handset" or r[2] == b"1000"]
        require(len(handset) == 1 and handset[0][0] == b"handset" and handset[0][2] == b"1000"
                and (name == "etc/group" or handset[0][3] == b"1000"), "Unexpected handset account")


def check_packages(source):
    for package, version in VERSIONS.items():
        desc = source / "var/lib/pacman/local" / f"{package}-{version}" / "desc"
        fields = READ(desc, 1 << 20).decode("utf-8").splitlines()
        for key, value in (("%NAME%", package), ("%VERSION%", version)):
            require(fields.count(key) == 1 and fields[fields.index(key) + 1:fields.index(key) + 2] == [value],
                    f"Expected {package} {version}")
    for link, target in SONAMES.items():
        path = source / "usr/lib" / link
        require(path.parent.resolve(strict=True) == path.parent and path.is_symlink()
                and os.readlink(path) == target, f"Unexpected source library link for {link}")


def check_modules(root, source):
    # The compact selector carries the full indexes from the same pack-root
    # stage. Check the added subgraph without regenerating unrelated indexes.
    base = root / MODULES
    dep = READ(base / "modules.dep", 8 << 20)
    require(dep == READ(source / MODULES / "modules.dep", 8 << 20)
            and READ(base / "modules.dep.bin", 8 << 20) == READ(source / MODULES / "modules.dep.bin", 8 << 20),
            "Module indexes do not match the source stage")
    index = {name: deps.split() for name, sep, deps in
             (line.partition(":") for line in dep.decode("ascii").splitlines()) if sep}
    planned = {"kernel/" + name for name in DRIVERS}
    selected = {name.removeprefix(MODULES + "/") for name in SELECT["manifest"]() if name.endswith(".ko")}
    for name in planned:
        require(name in index, f"Module absent from the selected kernel index: {name}")
        for dependency in index[name]:
            if dependency not in planned:
                path = base / dependency
                require(dependency in selected and path.resolve(strict=True) == path and path.is_file(),
                        "Missing compact Wi-Fi module dependency")


def firmware_manifest(data):
    require(set(data) == set(FW_NAMES), "Unexpected Wi-Fi firmware selection")
    return "".join(f"{sha256(data[name]).hexdigest()}  {name}\n" for name in sorted(data)).encode("ascii")


def install(root: Path, source: Path, wifi: Path, regdb: Path):
    """Add just the opt-in local controller, its panel and WLAN dependencies."""
    for path in (root, source, wifi, regdb):
        require(path.is_absolute() and path.name and path.resolve(strict=True) == path and path.is_dir(),
                "Use canonical, ordinary staging directories")
    check_layout(root, source)
    check_packages(source)
    check_modules(root, source)
    firmware = FW["verified"](wifi, FW["WIFI"]) | FW["regulatory_files"](regdb)
    data = {MANIFEST: firmware_manifest(firmware)}
    data.update({FW_DIR + "/" + name: value for name, value in firmware.items()})
    for name, obj in references().items():
        data[name] = READ(obj, 1 << 20) if isinstance(obj, Path) else obj
    planned = additions()
    for name in planned.keys() - data.keys() - LINKS.keys():
        content = READ(source / name, 32 << 20, executable=name in BINS)
        if name.endswith(".ko"):
            require(content[:7] == b"\x7fELF\x02\x01\x01" and content[16:20] == b"\x01\x00\xb7\x00"
                    and f"vermagic={SELECT['RELEASE']} ".encode("ascii") in content,
                    f"Expected a matching AArch64 kernel module at {name}")
        data[name] = content

    with ExitStack() as rollback:
        for name in sorted(directories()):
            path = root / name
            path.mkdir(mode=0o755)
            rollback.callback(path.rmdir)
            path.chmod(0o755)
        for name, mode in planned.items():
            path = root / name
            if isinstance(mode, str):
                path.symlink_to(mode)
                rollback.callback(path.unlink)
            else:
                with path.open("xb") as stream:
                    rollback.callback(path.unlink)
                    stream.write(data[name])
                    os.fchmod(stream.fileno(), mode)
        # Ask the staged loader to trace every application's dependency chain
        # and the dynamically loaded Wi-Fi plugin as the unprivileged handset.
        for name in (*BINS, PLUGIN):
            subprocess.run(["chroot", "--userspec=1000:1000", str(root),
                            "/usr/lib/ld-linux-aarch64.so.1", "--list", "/" + name],
                           check=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, timeout=15)
        rollback.pop_all()
