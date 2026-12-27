#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Statically check built-in Akita USB-device/NCM prerequisites.

This checker reads only a kernel output directory's .config, built-in-module
metadata, release string, and one Akita DTB through fdtget. It does not inspect
or access a running device, load modules, or extract an image.
"""

from __future__ import annotations

import argparse
import json
import re
import stat
import subprocess
import sys
from pathlib import Path


class EarlyUSBError(ValueError):
    """The kernel output is missing a required early-boot prerequisite."""


BUILTIN_CONFIG = (
    "NET",
    "INET",
    "NETDEVICES",
    "DEVTMPFS",
    "BLK_DEV_LOOP",
    "SQUASHFS",
    "SQUASHFS_ZSTD",
    "ZSTD_DECOMPRESS",
    "OVERLAY_FS",
    "USB_DWC3",
    "USB_DWC3_DUAL_ROLE",
    "USB_GADGET",
    "USB_LIBCOMPOSITE",
    "USB_U_ETHER",
    "USB_F_NCM",
    "USB_CONFIGFS",
    "USB_CONFIGFS_NCM",
    "CONFIGFS_FS",
    "PHY_EXYNOS5_USBDRD",
    "PHY_SAMSUNG_USB2",
    "COMMON_CLK",
    "COMMON_CLK_SAMSUNG",
    "EXYNOS_PMU",
    "MFD_SYSCON",
    "REGMAP_MMIO",
)
BUILTIN_OBJECTS = (
    "kernel/drivers/usb/dwc3/dwc3.ko",
    "kernel/drivers/usb/gadget/libcomposite.ko",
    "kernel/drivers/usb/gadget/function/u_ether.ko",
    "kernel/drivers/usb/gadget/function/usb_f_ncm.ko",
    "kernel/drivers/phy/samsung/phy-exynos5-usbdrd.ko",
    "kernel/drivers/phy/phy-snps-eusb2.ko",
)
OF_ALIASES = (
    "dwc3.alias=of:N*T*Csnps,dwc3",
    "phy_exynos5_usbdrd.alias=of:N*T*Cgoogle,zuma-usb32drd-phy",
    "phy_snps_eusb2.alias=of:N*T*Csamsung,exynos2200-eusb2-phy",
)
DEFAULT_DTB = Path("arch/arm64/boot/dts/exynos/google/zuma-akita.dtb")
MAX_CONFIG_BYTES = 4 * 1024 * 1024
MAX_MODULES_BYTES = 32 * 1024 * 1024
MAX_DTB_BYTES = 4 * 1024 * 1024


def _read_regular(path: Path, limit: int) -> bytes:
    try:
        info = path.lstat()
    except OSError as exc:
        raise EarlyUSBError(f"cannot read required file {path.name}") from exc
    if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
        raise EarlyUSBError(f"{path.name} is not a regular file within the size limit")
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise EarlyUSBError(f"cannot read required file {path.name}") from exc
    if len(data) != info.st_size:
        raise EarlyUSBError(f"{path.name} changed while it was being read")
    return data


def _parse_config(data: bytes) -> dict[str, str]:
    try:
        lines = data.decode("ascii").splitlines()
    except UnicodeDecodeError as exc:
        raise EarlyUSBError(".config is not ASCII") from exc
    values: dict[str, str] = {}
    for line in lines:
        match = re.fullmatch(r"CONFIG_([A-Z0-9_]+)=(.*)", line)
        if match:
            values[match.group(1)] = match.group(2)
            continue
        match = re.fullmatch(r"# CONFIG_([A-Z0-9_]+) is not set", line)
        if match:
            values[match.group(1)] = "n"
    return values


def _fdtget(executable: str, dtb: Path, node: str, prop: str, kind: str = "s") -> list[str]:
    try:
        result = subprocess.run(
            [executable, "-t", kind, str(dtb), node, prop],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise EarlyUSBError(f"fdtget could not read {node}:{prop}") from exc
    if result.returncode != 0:
        raise EarlyUSBError(f"DTB is missing {node}:{prop}")
    return result.stdout.strip().split()


def _cells(executable: str, dtb: Path, node: str, prop: str) -> list[int]:
    tokens = _fdtget(executable, dtb, node, prop, "x")
    try:
        return [int(token, 16) for token in tokens]
    except ValueError as exc:
        raise EarlyUSBError(f"DTB has invalid cells at {node}:{prop}") from exc


def _verify_dtb(dtb: Path, fdtget: str) -> dict[str, object]:
    info = dtb.stat()
    if not stat.S_ISREG(info.st_mode) or info.st_size < 40 or info.st_size > MAX_DTB_BYTES:
        raise EarlyUSBError("Akita DTB is not a small regular flattened device tree")
    with dtb.open("rb") as source:
        if source.read(4) != b"\xd0\x0d\xfe\xed":
            raise EarlyUSBError("Akita DTB has invalid FDT magic")
    root_compatible = _fdtget(fdtget, dtb, "/", "compatible")
    if root_compatible != ["google,zuma-akita", "google,zuma"]:
        raise EarlyUSBError("DTB root compatible is not the expected Akita/Zuma pair")
    bootargs = _fdtget(fdtget, dtb, "/chosen", "bootargs")
    if "rdinit=/init" not in bootargs:
        raise EarlyUSBError("DTB bootargs do not select rdinit=/init")

    soc = "/soc@0"
    try:
        children = subprocess.run(
            [fdtget, "-l", str(dtb), soc],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise EarlyUSBError("fdtget could not list Akita SoC nodes") from exc
    if children.returncode != 0:
        raise EarlyUSBError("DTB has no Akita /soc@0 node")
    controllers: list[str] = []
    for child in children.stdout.splitlines():
        if not child.startswith("usb@"):
            continue
        node = f"{soc}/{child}"
        try:
            compatible = _fdtget(fdtget, dtb, node, "compatible")
        except EarlyUSBError:
            continue
        if "snps,dwc3" in compatible:
            controllers.append(node)
    if len(controllers) != 1:
        raise EarlyUSBError("DTB must contain exactly one SoC snps,dwc3 controller")
    controller = controllers[0]
    if _fdtget(fdtget, dtb, controller, "status") != ["okay"]:
        raise EarlyUSBError("Akita DWC3 controller is not enabled")
    if _fdtget(fdtget, dtb, controller, "dr_mode") != ["peripheral"]:
        raise EarlyUSBError("Akita DWC3 controller is not fixed to peripheral mode")
    if _fdtget(fdtget, dtb, controller, "maximum-speed") != ["high-speed"]:
        raise EarlyUSBError("Akita DWC3 maximum-speed is not high-speed")
    if _fdtget(fdtget, dtb, controller, "phy-names") != ["usb2-phy"]:
        raise EarlyUSBError("Akita DWC3 does not name its expected USB2 PHY")

    drd = f"{soc}/phy@11100000"
    hs = f"{soc}/phy@11110000"
    if "google,zuma-usb32drd-phy" not in _fdtget(fdtget, dtb, drd, "compatible"):
        raise EarlyUSBError("DTB has the wrong Akita USB32DRD PHY compatible")
    if _fdtget(fdtget, dtb, drd, "status") != ["okay"]:
        raise EarlyUSBError("Akita USB32DRD PHY is not enabled")
    if _fdtget(fdtget, dtb, drd, "clock-names") != ["phy"]:
        raise EarlyUSBError("Akita USB32DRD PHY does not name its clock supplier")
    if _fdtget(fdtget, dtb, drd, "phy-names") != ["hs"]:
        raise EarlyUSBError("Akita USB32DRD PHY does not name its eUSB2 supplier")
    if "samsung,exynos2200-eusb2-phy" not in _fdtget(fdtget, dtb, hs, "compatible"):
        raise EarlyUSBError("DTB has no Exynos eUSB2 PHY supplier compatible")
    if _fdtget(fdtget, dtb, hs, "status") != ["okay"]:
        raise EarlyUSBError("Akita eUSB2 PHY supplier is not enabled")

    controller_phys = _cells(fdtget, dtb, controller, "phys")
    drd_phandle = _cells(fdtget, dtb, drd, "phandle")
    drd_phys = _cells(fdtget, dtb, drd, "phys")
    hs_phandle = _cells(fdtget, dtb, hs, "phandle")
    if len(controller_phys) != 2 or controller_phys[0] != drd_phandle[0] or controller_phys[1] != 0:
        raise EarlyUSBError("DWC3 does not reference the expected USB32DRD PHY")
    if drd_phys != hs_phandle:
        raise EarlyUSBError("USB32DRD PHY does not reference the expected eUSB2 supplier")

    clock_provider = "/clock-usb-stub"
    drd_clocks = _cells(fdtget, dtb, drd, "clocks")
    clock_phandle = _cells(fdtget, dtb, clock_provider, "phandle")
    if drd_clocks != clock_phandle or _fdtget(fdtget, dtb, clock_provider, "compatible") != ["fixed-clock"]:
        raise EarlyUSBError("Akita USB PHY fixed-clock supplier is missing or mismatched")
    if _fdtget(fdtget, dtb, hs, "clock-names") != ["ref", "bus", "ctrl"]:
        raise EarlyUSBError("Akita eUSB2 PHY has unexpected clock supplier names")
    if _cells(fdtget, dtb, hs, "clocks") != clock_phandle * 3:
        raise EarlyUSBError("Akita eUSB2 PHY does not reference the expected fixed clock")
    pmu = f"{soc}/system-controller@15460000"
    pmu_ref = _cells(fdtget, dtb, drd, "samsung,pmu-syscon")
    pmu_phandle = _cells(fdtget, dtb, pmu, "phandle")
    if pmu_ref != pmu_phandle or "google,zuma-pmu" not in _fdtget(fdtget, dtb, pmu, "compatible"):
        raise EarlyUSBError("Akita USB PHY PMU/syscon supplier is missing or mismatched")
    return {
        "controller": controller,
        "mode": "peripheral",
        "maximum_speed": "high-speed",
        "usb32drd_phy": drd,
        "eusb2_phy": hs,
        "clock_supplier": clock_provider,
        "pmu_syscon_supplier": pmu,
    }


def verify_early_usb(kernel_out: Path, dtb: Path | None = None, fdtget: str = "fdtget") -> dict[str, object]:
    """Verify the build-time prerequisites for an early Akita NCM gadget."""
    output = Path(kernel_out).expanduser().absolute()
    if not output.is_dir():
        raise EarlyUSBError("kernel output path is not a directory")
    config_path = output / ".config"
    modules_path = output / "modules.builtin"
    modinfo_path = output / "modules.builtin.modinfo"
    release_path = output / "include/config/kernel.release"
    selected_dtb = (output / DEFAULT_DTB) if dtb is None else Path(dtb).expanduser().absolute()
    try:
        resolved_output = output.resolve(strict=True)
        resolved_dtb = selected_dtb.resolve(strict=True)
        resolved_dtb.relative_to(resolved_output)
    except (OSError, ValueError) as exc:
        raise EarlyUSBError("DTB must be inside the selected kernel output directory") from exc
    config = _parse_config(_read_regular(config_path, MAX_CONFIG_BYTES))
    missing = [name for name in BUILTIN_CONFIG if config.get(name) != "y"]
    if config.get("SCSI_UFSHCD") == "y":
        missing.append("SCSI_UFSHCD must not be built in (native/init storage guard)")
    if missing:
        raise EarlyUSBError("required built-in config missing: " + ", ".join(missing))

    try:
        module_text = _read_regular(modules_path, MAX_MODULES_BYTES).decode("ascii", "strict").splitlines()
    except UnicodeDecodeError as exc:
        raise EarlyUSBError("modules.builtin is not ASCII") from exc
    module_set = set(module_text)
    missing_modules = [name for name in BUILTIN_OBJECTS if name not in module_set]
    if missing_modules:
        raise EarlyUSBError("required driver objects are not built in: " + ", ".join(missing_modules))
    modinfo_data = _read_regular(modinfo_path, MAX_MODULES_BYTES)
    modinfo = set(modinfo_data.split(b"\0"))
    missing_aliases = [alias for alias in OF_ALIASES if alias.encode("ascii") not in modinfo]
    if missing_aliases:
        raise EarlyUSBError("built-in OF aliases missing: " + ", ".join(missing_aliases))
    try:
        release = release_path.read_text(encoding="ascii").strip()
    except (OSError, UnicodeDecodeError) as exc:
        raise EarlyUSBError("kernel release file is not readable ASCII") from exc
    if not re.fullmatch(r"[A-Za-z0-9.+_-]{1,128}", release):
        raise EarlyUSBError("kernel release has an invalid format")
    dtb_result = _verify_dtb(resolved_dtb, fdtget)
    return {
        "status": "verified",
        "release": release,
        "dtb": str(resolved_dtb),
        "controller": dtb_result["controller"],
        "mode": dtb_result["mode"],
        "maximum_speed": dtb_result["maximum_speed"],
        "built_in": list(BUILTIN_OBJECTS),
        "suppliers": {
            "usb32drd_phy": dtb_result["usb32drd_phy"],
            "eusb2_phy": dtb_result["eusb2_phy"],
            "clock": dtb_result["clock_supplier"],
            "pmu_syscon": dtb_result["pmu_syscon_supplier"],
        },
        "ram_root_support": True,
        "network_stack": True,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kernel_out", type=Path, help="built kernel output directory")
    parser.add_argument("--dtb", type=Path, help="matching DTB inside kernel_out (defaults to Akita output path)")
    parser.add_argument("--fdtget", default="fdtget", help="device-tree fdtget executable")
    args = parser.parse_args(argv)
    try:
        result = verify_early_usb(args.kernel_out, args.dtb, args.fdtget)
    except (EarlyUSBError, UnicodeDecodeError) as exc:
        print(f"early-usb-check: rejected ({exc})", file=sys.stderr)
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
