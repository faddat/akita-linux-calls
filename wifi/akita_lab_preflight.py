#!/usr/bin/env python3
"""Read-only static preflight for a compiled Akita kernel and device tree."""

from __future__ import annotations

import argparse
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Sequence

PCIE_NODE = "/soc@0/pcie@13120000"
PCI_BRIDGE_NODE = f"{PCIE_NODE}/pcie@0,0"
WIFI_NODE = f"{PCI_BRIDGE_NODE}/wifi@0,0"
PHY_NODE = "/soc@0/phy@13160000"
UART_NODE = "/soc@0/usi@155d00c0/serial@155d0000"
BT_NODE = f"{UART_NODE}/bluetooth"
DMA_NODE = "/reserved-memory/wifi-dma-pool"
FOUR_GIB = 1 << 32

WIFI_CONFIG = {
    "CONFIG_BRCMFMAC": "m",
    "CONFIG_BRCMFMAC_PCIE": "y",
    "CONFIG_BRCMUTIL": "m",
    "CONFIG_CFG80211": "m",
    "CONFIG_MAC80211": "m",
    "CONFIG_PCIE_GS201": "m",
    "CONFIG_PHY_ZUMA_PCIE": "m",
    "CONFIG_PCI_PWRCTRL_GENERIC": "y",
    "CONFIG_DMA_RESTRICTED_POOL": "y",
    "CONFIG_FW_LOADER": "y",
}
BT_CONFIG = {
    "CONFIG_BT": "m",
    "CONFIG_BT_BREDR": "y",
    "CONFIG_BT_HCIUART": "m",
    "CONFIG_BT_HCIUART_SERDEV": "y",
    "CONFIG_BT_HCIUART_H4": "y",
    "CONFIG_BT_HCIUART_BCM": "y",
    "CONFIG_SERIAL_DEV_BUS": "y",
    "CONFIG_FW_LOADER": "y",
}

Runner = Callable[..., subprocess.CompletedProcess[str]]


@dataclass(frozen=True)
class Finding:
    area: str
    status: str
    detail: str


def parse_config(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        match = re.fullmatch(r"(CONFIG_[A-Z0-9_]+)=(.*)", line)
        if match:
            values[match.group(1)] = match.group(2)
        else:
            match = re.fullmatch(r"# (CONFIG_[A-Z0-9_]+) is not set", line)
            if match:
                values[match.group(1)] = "n"
    return values


def _config_findings(config: dict[str, str]) -> list[Finding]:
    findings: list[Finding] = []
    for area, expected in (("Wi-Fi Kconfig", WIFI_CONFIG), ("Bluetooth Kconfig", BT_CONFIG)):
        missing = [f"{key}={value}" for key, value in expected.items() if config.get(key) != value]
        findings.append(
            Finding(
                area,
                "FAIL" if missing else "PASS",
                "missing or mismatched: " + ", ".join(missing) if missing else "required modules and buses are configured",
            )
        )
    rfcomm = config.get("CONFIG_BT_RFCOMM", "unknown")
    findings.append(
        Finding(
            "Bluetooth HFP support",
            "NOTE" if rfcomm in ("n", "unknown") else "PASS",
            "CONFIG_BT_RFCOMM is not enabled; HFP call-control support is missing"
            if rfcomm == "n"
            else ("RFCOMM is enabled" if rfcomm != "unknown" else "CONFIG_BT_RFCOMM was not recorded"),
        )
    )
    le = config.get("CONFIG_BT_LE", "unknown")
    findings.append(
        Finding(
            "Bluetooth LE support",
            "NOTE" if le == "n" else ("PASS" if le == "y" else "INFO"),
            "CONFIG_BT_LE is not enabled; Bluetooth LE accessories are unavailable"
            if le == "n"
            else ("Bluetooth LE is enabled" if le == "y" else "CONFIG_BT_LE was not recorded"),
        )
    )
    return findings


def _fdt(
    executable: str,
    dtb: Path,
    node: str,
    prop: str,
    kind: str,
    runner: Runner,
) -> str | None:
    try:
        result = runner(
            [executable, "-t", kind, str(dtb), node, prop],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            check=False,
        )
    except OSError:
        return None
    if result.returncode != 0:
        return None
    return (result.stdout or "").strip()


def _fdt_props(
    executable: str, dtb: Path, node: str, runner: Runner
) -> set[str] | None:
    try:
        result = runner(
            [executable, "-p", str(dtb), node],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            check=False,
        )
    except OSError:
        return None
    if result.returncode != 0:
        return None
    return set((result.stdout or "").split())


def _ints(raw: str | None) -> list[int] | None:
    if not raw:
        return None
    try:
        return [int(value, 16) for value in raw.split()]
    except ValueError:
        return None


def _dtb_findings(dtb: Path, fdtget: str, runner: Runner, *, wifi_only: bool = False) -> list[Finding]:
    findings: list[Finding] = []

    def string(area: str, node: str, prop: str, expected: str) -> None:
        value = _fdt(fdtget, dtb, node, prop, "s", runner)
        ok = value is not None and expected in value.split()
        findings.append(
            Finding(area, "PASS" if ok else "FAIL", f"expected {expected}" if not ok else "compiled value matches")
        )

    def scalar(area: str, node: str, prop: str, expected: int) -> None:
        values = _ints(_fdt(fdtget, dtb, node, prop, "x", runner))
        ok = values == [expected]
        findings.append(
            Finding(area, "PASS" if ok else "FAIL", f"expected 0x{expected:x}" if not ok else "compiled value matches")
        )

    string("DT root", "/", "compatible", "google,zuma-akita")
    string("Wi-Fi PCI host", PCIE_NODE, "compatible", "google,zuma-pcie")
    status = _fdt(fdtget, dtb, PCIE_NODE, "status", "s", runner)
    findings.append(
        Finding("Wi-Fi PCI host status", "PASS" if status == "okay" else "FAIL", "status okay" if status == "okay" else "host is not enabled")
    )
    scalar("Wi-Fi PCI lanes", PCIE_NODE, "num-lanes", 1)
    scalar("Wi-Fi PCI generation", PCIE_NODE, "max-link-speed", 2)
    props = _fdt_props(fdtget, dtb, PCI_BRIDGE_NODE, runner)
    aspm_ok = props is not None and {"aspm-no-l0s", "aspm-no-l1"} <= props
    findings.append(
        Finding("Wi-Fi ASPM", "PASS" if aspm_ok else "FAIL", "L0s and L1 disabled" if aspm_ok else "expected aspm-no-l0s and aspm-no-l1")
    )
    string("Wi-Fi device", WIFI_NODE, "compatible", "pci14e4,4449")
    string("Wi-Fi board type", WIFI_NODE, "brcm,board-type", "google,zuma-akita")

    wifi_region = _ints(_fdt(fdtget, dtb, WIFI_NODE, "memory-region", "x", runner))
    pool_phandle = _ints(_fdt(fdtget, dtb, DMA_NODE, "phandle", "x", runner))
    region_matches = wifi_region is not None and len(wifi_region) == 1 and wifi_region == pool_phandle
    pool_size = _ints(_fdt(fdtget, dtb, DMA_NODE, "size", "x", runner))
    alloc = _ints(_fdt(fdtget, dtb, DMA_NODE, "alloc-ranges", "x", runner))
    pool_ok = (
        region_matches
        and pool_size == [0x1000000]
        and alloc is not None
        and len(alloc) == 3
        and ((alloc[0] << 32) | alloc[1]) + alloc[2] <= FOUR_GIB
    )
    findings.append(
        Finding(
            "Wi-Fi restricted DMA pool",
            "PASS" if pool_ok else "FAIL",
            "16 MiB pool referenced below 4 GiB" if pool_ok else "pool reference, size, or allocation range is incorrect",
        )
    )

    if not wifi_only:
        string("Bluetooth UART", UART_NODE, "compatible", "google,zuma-uart")
        uart_status = _fdt(fdtget, dtb, UART_NODE, "status", "s", runner)
        findings.append(
            Finding("Bluetooth UART status", "PASS" if uart_status == "okay" else "FAIL", "status okay" if uart_status == "okay" else "UART is not enabled")
        )
        string("Bluetooth controller", BT_NODE, "compatible", "brcm,bcm4383-bt")
        bt_speed = _ints(_fdt(fdtget, dtb, BT_NODE, "max-speed", "x", runner))
        findings.append(
            Finding("Bluetooth UART speed", "PASS" if bt_speed == [3000000] else "FAIL", "3 Mbaud" if bt_speed == [3000000] else "expected 3 Mbaud")
        )
    string("Zuma PCIe PHY", PHY_NODE, "compatible", "google,zuma-pcie-phy")
    return findings


def _package_findings(package_root: Path | None) -> list[Finding]:
    if package_root is None:
        return [Finding("Akita device package", "SKIP", "no package root supplied")]
    vendor = package_root / "vendor"
    wifi_guard = vendor / "modprobe.d/omamobile-wifi.conf"
    wifi_start = package_root / "bin/omamobile-wifi-start"
    wifi_service = vendor / "systemd/system/omamobile-wifi.service"
    usb_conf = vendor / "NetworkManager/conf.d/10-omamobile-usb.conf"
    powersave = vendor / "NetworkManager/conf.d/zz-omamobile-wifi-powersave.conf"
    bt_helper = package_root / "bin/omamobile-bt-addr"
    bt_rule = vendor / "udev/rules.d/80-omamobile-bt-addr.rules"
    bt_service = vendor / "systemd/system/omamobile-bt-addr@.service"
    findings = [
        Finding(
            "Akita Wi-Fi module gate",
            "WARN" if not any(p.exists() for p in (wifi_guard, wifi_start, wifi_service)) else "PASS",
            "package has no Wi-Fi module blacklist or guarded start service"
            if not any(p.exists() for p in (wifi_guard, wifi_start, wifi_service))
            else "a Wi-Fi module gate/start file exists; inspect package locally",
        ),
        Finding(
            "Akita USB NetworkManager guard",
            "PASS" if usb_conf.is_file() and "interface-name:usb0" in usb_conf.read_text(errors="ignore") else "FAIL",
            "USB SSH interface usb0 is unmanaged" if usb_conf.is_file() and "interface-name:usb0" in usb_conf.read_text(errors="ignore") else "USB unmanaged rule missing",
        ),
        Finding(
            "Akita Wi-Fi power-save setting",
            "PASS" if powersave.is_file() and "wifi.powersave=3" in powersave.read_text(errors="ignore") else "FAIL",
            "NetworkManager power save is enabled" if powersave.is_file() and "wifi.powersave=3" in powersave.read_text(errors="ignore") else "expected wifi.powersave=3",
        ),
        Finding(
            "Akita Bluetooth address setup",
            "PASS" if bt_helper.is_file() and bt_rule.is_file() and bt_service.is_file() else "WARN",
            "runtime address helper and udev service are packaged" if bt_helper.is_file() and bt_rule.is_file() and bt_service.is_file() else "Bluetooth address helper/rule/service is incomplete",
        ),
    ]
    version = package_root / "version"
    if version.is_file():
        value = version.read_text(errors="ignore").strip()
        findings.append(Finding("Akita package version", "INFO", value if re.fullmatch(r"[0-9.]+", value) else "version present"))
    return findings


def _firmware_findings(firmware_roots: Sequence[Path]) -> list[Finding]:
    if not firmware_roots:
        return [Finding("Owner firmware", "SKIP", "no local firmware root supplied")]
    # The isolated DT-only builder needs neither firmware helper.
    from akita_wifi import FIRMWARE_FILES
    from stage_bluetooth import DESTINATION as BT_FIRMWARE_FILE

    expected = [*(f"brcm/{name}" for name in FIRMWARE_FILES), BT_FIRMWARE_FILE]
    missing = [name for name in expected if not any((root / name).is_file() for root in firmware_roots)]
    return [
        Finding(
            "Owner firmware files",
            "FAIL" if missing else "PASS",
            f"{len(expected) - len(missing)}/{len(expected)} expected files present"
            + ("; missing " + ", ".join(missing) if missing else ""),
        )
    ]


def preflight(
    config_path: Path,
    dtb: Path,
    *,
    fdtget: str = "fdtget",
    package_root: Path | None = None,
    firmware_roots: Sequence[Path] = (),
    runner: Runner = subprocess.run,
) -> list[Finding]:
    findings = _config_findings(parse_config(config_path))
    findings.extend(_dtb_findings(dtb, fdtget, runner))
    findings.extend(_package_findings(package_root))
    findings.extend(_firmware_findings(firmware_roots))
    return findings


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--config", type=Path, help="compiled kernel .config")
    mode.add_argument("--wifi-dtb-only", action="store_true", help="check only the Akita Wi-Fi and PCIe PHY device tree")
    parser.add_argument("--dtb", type=Path, required=True, help="compiled Akita DTB")
    parser.add_argument("--package-root", type=Path, help="Omamobile Akita package source root")
    parser.add_argument("--firmware-root", type=Path, action="append", default=[], help="private root containing brcm/ firmware files; may be repeated")
    parser.add_argument("--fdtget", default="fdtget", help="fdtget executable")
    args = parser.parse_args(argv)
    if args.wifi_dtb_only:
        if args.package_root is not None or args.firmware_root:
            parser.error("--wifi-dtb-only accepts no package or firmware roots")
        findings = _dtb_findings(args.dtb, args.fdtget, subprocess.run, wifi_only=True)
    else:
        findings = preflight(
            args.config,
            args.dtb,
            fdtget=args.fdtget,
            package_root=args.package_root,
            firmware_roots=args.firmware_root,
        )
    for finding in findings:
        print(f"{finding.status:<5} {finding.area}: {finding.detail}")
    print("Static preflight only; no modules were loaded and no radios were activated.")
    return 1 if any(f.status == "FAIL" for f in findings) else 0


if __name__ == "__main__":
    raise SystemExit(main())
