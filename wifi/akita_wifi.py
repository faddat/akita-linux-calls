#!/usr/bin/env python3
"""Read-only Akita BCM4383 readiness, with a separate one-shot connect mode."""

from __future__ import annotations

import argparse
import getpass
import subprocess
import sys
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Sequence


SYS_ROOT = Path("/sys")
FIRMWARE_ROOTS = (
    Path("/usr/lib/firmware/updates/brcm"),
    Path("/lib/firmware/updates/brcm"),
    Path("/usr/lib/firmware/brcm"),
    Path("/lib/firmware/brcm"),
)
PROTECTED_INTERFACES = frozenset(("usb0", "eth0", "eth1"))
EXPECTED_COMPATIBLE = b"google,zuma-akita"
EXPECTED_VENDOR = "0x14e4"
EXPECTED_DEVICE = "0x4449"
FIRMWARE_FILES = (
    "brcmfmac4383-pcie.google,zuma-akita.bin",
    "brcmfmac4383-pcie.google,zuma-akita.txt",
    "brcmfmac4383-pcie.google,zuma-akita.clm_blob",
    "brcmfmac4383-pcie.google,zuma-akita.txcap_blob",
)
NMCLI = "nmcli"

Runner = Callable[..., subprocess.CompletedProcess[str]]


@dataclass(frozen=True)
class Readiness:
    board_ok: bool
    pci_found: bool
    driver: str
    interfaces: tuple[str, ...]
    firmware_present: tuple[bool, ...]
    networkmanager: str
    networkmanager_device: str

    @property
    def wifi_interface(self) -> str | None:
        if len(self.interfaces) == 1 and self.interfaces[0] not in PROTECTED_INTERFACES:
            return self.interfaces[0]
        return None

    @property
    def ready(self) -> bool:
        return (
            self.board_ok
            and self.pci_found
            and self.driver == "brcmfmac"
            and self.wifi_interface is not None
            and all(self.firmware_present)
            and self.networkmanager == "active"
            and self.networkmanager_device
            not in ("unavailable", "unmanaged", "unknown", "failed", "not queried")
        )


def _read(path: Path) -> bytes:
    try:
        return path.read_bytes()
    except OSError:
        return b""


def _networkmanager_state(runner: Runner) -> str:
    try:
        active = runner(
            ["systemctl", "is-active", "--quiet", "NetworkManager"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            text=True,
            check=False,
        )
        if active.returncode == 0:
            return "active"
        enabled = runner(
            ["systemctl", "is-enabled", "NetworkManager"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            check=False,
        )
    except OSError:
        return "unavailable"
    if enabled.stdout.strip() == "masked":
        return "masked"
    if enabled.returncode == 0:
        return "inactive"
    return "unavailable"


def _networkmanager_device_state(interface: str | None, nm_state: str, runner: Runner) -> str:
    if interface is None or nm_state != "active":
        return "not queried"
    try:
        result = runner(
            ["nmcli", "-g", "GENERAL.STATE", "device", "show", interface],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            check=False,
        )
    except OSError:
        return "unavailable"
    if result.returncode != 0:
        return "unavailable"
    raw = (result.stdout or "").strip().split(maxsplit=1)
    try:
        state_code = int(raw[0])
    except (IndexError, ValueError):
        return "unknown"
    # Print only a coarse state, never nmcli's raw output.
    if state_code == 10:
        return "unmanaged"
    if state_code == 20:
        return "unavailable"
    if state_code == 30:
        return "disconnected"
    if state_code in (40, 50, 60, 70, 80, 90, 110):
        return "connecting"
    if state_code == 100:
        return "connected"
    if state_code == 120:
        return "failed"
    return "unknown"


def inspect(
    sys_root: Path = SYS_ROOT,
    firmware_roots: Sequence[Path] = FIRMWARE_ROOTS,
    runner: Runner = subprocess.run,
) -> Readiness:
    compatible = _read(sys_root / "firmware/devicetree/base/compatible")
    board_ok = EXPECTED_COMPATIBLE in compatible.split(b"\0")
    pci_root = sys_root / "bus/pci/devices"
    matches = []
    try:
        devices = sorted(pci_root.iterdir())
    except OSError:
        devices = []
    for device in devices:
        if _read(device / "vendor").decode(errors="ignore").strip().lower() != EXPECTED_VENDOR:
            continue
        if _read(device / "device").decode(errors="ignore").strip().lower() != EXPECTED_DEVICE:
            continue
        matches.append(device)

    device = matches[0] if len(matches) == 1 else None
    driver = "unbound"
    interfaces: tuple[str, ...] = ()
    if device is not None:
        try:
            driver = device.joinpath("driver").resolve(strict=True).name
        except OSError:
            pass
        try:
            interfaces = tuple(sorted(p.name for p in (device / "net").iterdir()))
        except OSError:
            pass

    firmware_present = tuple(
        any((root / filename).is_file() for root in firmware_roots)
        for filename in FIRMWARE_FILES
    )
    networkmanager = _networkmanager_state(runner)
    networkmanager_device = _networkmanager_device_state(
        interfaces[0] if len(interfaces) == 1 else None,
        networkmanager,
        runner,
    )
    return Readiness(
        board_ok=board_ok,
        pci_found=device is not None,
        driver=driver,
        interfaces=interfaces,
        firmware_present=firmware_present,
        networkmanager=networkmanager,
        networkmanager_device=networkmanager_device,
    )


def render_status(state: Readiness) -> str:
    if not state.board_ok:
        board = "not confirmed"
    else:
        board = "confirmed"
    if not state.pci_found:
        pci = "not found or ambiguous"
    else:
        pci = "found"
    if state.wifi_interface is None:
        netdev = "not ready"
    else:
        netdev = f"present ({state.wifi_interface})"
    fw_count = sum(state.firmware_present)
    lines = [
        f"Akita device tree: {board}",
        f"BCM4383 PCI device: {pci}",
        f"brcmfmac binding: {state.driver if state.driver == 'brcmfmac' else 'not bound'}",
        f"Wi-Fi network interface: {netdev}",
        f"Akita Wi-Fi firmware files: {fw_count}/{len(FIRMWARE_FILES)} present",
        f"NetworkManager: {state.networkmanager}",
        f"NetworkManager Akita Wi-Fi device: {state.networkmanager_device}",
        "SSH links usb0, eth0, eth1: untouched",
        "Network scan or connection attempt: not run",
        f"Readiness: {'ready for explicit manual use' if state.ready else 'not ready'}",
    ]
    return "\n".join(lines)


def _run_nmcli(args: list[str], runner: Runner) -> bool:
    """Run nmcli without copying its stdout/stderr into tool output."""
    try:
        result = runner(
            args,
            stdin=None,
            stdout=None,
            stderr=None,
            text=True,
            check=False,
        )
    except OSError:
        return False
    return result.returncode == 0


def connect_once(ssid: str, state: Readiness, runner: Runner = subprocess.run) -> bool:
    """Create an unsaved, interface-bound WPA-PSK profile and prompt via nmcli."""
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise RuntimeError("manual connect requires an interactive TTY")
    if not state.ready or state.wifi_interface is None:
        raise RuntimeError("Akita Wi-Fi readiness checks did not pass")
    if not ssid or "\x00" in ssid or "\n" in ssid or "\r" in ssid:
        raise ValueError("network name is empty or contains an invalid control character")
    if state.wifi_interface in PROTECTED_INTERFACES:
        raise RuntimeError("refusing to use a protected SSH interface")

    profile = f"akita-wifi-once-{uuid.uuid4().hex}"
    add = [
        NMCLI,
        "connection",
        "add",
        "save",
        "no",
        "type",
        "wifi",
        "ifname",
        state.wifi_interface,
        "con-name",
        profile,
        "connection.autoconnect",
        "no",
        "802-11-wireless.ssid",
        ssid,
        "802-11-wireless-security.key-mgmt",
        "wpa-psk",
        "802-11-wireless-security.psk-flags",
        "2",
        "ipv4.method",
        "auto",
        "ipv4.never-default",
        "yes",
        "ipv4.ignore-auto-dns",
        "yes",
        "ipv6.method",
        "auto",
        "ipv6.never-default",
        "yes",
        "ipv6.ignore-auto-dns",
        "yes",
    ]
    if not _run_nmcli(add, runner):
        raise RuntimeError("NetworkManager refused the temporary Wi-Fi profile")
    up = [
        NMCLI,
        "--ask",
        "connection",
        "up",
        "id",
        profile,
        "ifname",
        state.wifi_interface,
    ]
    if not _run_nmcli(up, runner):
        _run_nmcli([NMCLI, "connection", "delete", "id", profile], runner)
        raise RuntimeError("NetworkManager did not activate the temporary Wi-Fi profile")
    return True


def _prompt_ssid() -> str:
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise RuntimeError("manual connect requires an interactive TTY")
    return getpass.getpass("Wi-Fi network name (input hidden): ")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--connect",
        action="store_true",
        help="manually connect on Akita Wi-Fi; credentials are requested by nmcli",
    )
    args = parser.parse_args(argv)
    state = inspect()
    if not args.connect:
        print(render_status(state))
        return 0 if state.ready else 1
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        print("Manual connect requires a terminal; no changes were made.")
        return 2
    if not state.ready:
        print("Akita Wi-Fi readiness checks did not pass; no changes were made.")
        return 1
    try:
        ssid = _prompt_ssid()
        connect_once(ssid, state)
    except (RuntimeError, ValueError) as exc:
        print(f"Wi-Fi connect stopped: {exc}")
        return 1
    finally:
        if "ssid" in locals():
            del ssid
    print("Wi-Fi is active on the Akita interface. The temporary profile is not saved.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
