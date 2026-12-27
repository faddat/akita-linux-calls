#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Check the offline Komodo RAM kernel, device tree and raw selector overlay."""

import argparse
import gzip
import hashlib
import json
import re
import stat
import subprocess
import zlib
from pathlib import Path

RELEASE = "7.3.0-rc6-komodo-ram-03014b76"
DTB = "arch/arm64/boot/dts/exynos/google/zumapro-komodo.dtb"
SELECTOR = "komodo-m1-overlay.dtbo"
BOOTARGS = "clk_ignore_unused pd_ignore_unused panic=10 mem_sleep_default=s2idle rdinit=/init"
BUILTINS = """
ARM64 ARCH_EXYNOS IKCONFIG BLK_DEV_INITRD BOOT_CONFIG RD_LZ4 DEVTMPFS BLK_DEV_LOOP
SQUASHFS SQUASHFS_ZSTD SQUASHFS_XATTR OVERLAY_FS TMPFS TMPFS_XATTR
VIRTIO VIRTIO_BLK VIRTIO_NET VIRTIO_MMIO VIRTIO_PCI VIRTIO_INPUT VIRTIO_CONSOLE
HW_RANDOM_VIRTIO SERIAL_AMBA_PL011_CONSOLE DRM_VIRTIO_GPU INPUT_EVDEV
NET NETDEVICES INET USB_DWC3 USB_DWC3_GENERIC_PLAT USB_DWC3_DUAL_ROLE USB_GADGET
CONFIGFS_FS USB_CONFIGFS USB_CONFIGFS_NCM USB_LIBCOMPOSITE USB_U_ETHER USB_F_NCM
PHY_EXYNOS5_USBDRD PHY_SNPS_EUSB2 COMMON_CLK_SAMSUNG EXYNOS_PMU MFD_SYSCON
SRAM EXYNOS_MBOX EXYNOS_ACPM_PROTOCOL GS101_ACPM_THERMAL MFD_SEC_ACPM
REGULATOR_S2MPS11 WATCHDOG S3C2410_WATCHDOG
""".split()
DISABLED = """
SCSI_UFSHCD SCSI_UFS_EXYNOS PHY_SAMSUNG_UFS EXYNOS_MODEM_IF PCIE_GS201_CP
EXYNOS_GNSS_IF_SPI TRUSTY GOOGLE_GSA CHARGER_MAX77759 CHARGER_MAX77779
DRM_GS_DECON GS201_AOC GS201_AOC_BOOT GS201_AOC_ALSA
""".split()
DRIVER_ALIASES = {
    "dwc3": "snps,dwc3",
    "phy_exynos5_usbdrd": "google,zuma-usb32drd-phy",
    "phy_snps_eusb2": "google,zumapro-eusb2-phy",
    "sec_acpm": "samsung,s2mpg14-pmic",
    "acpm_protocol": "google,zumapro-acpm-ipc",
    "gs101_acpm_tmu": "google,zumapro-acpm-tmu",
    "exynos_mailbox": "google,gs101-mbox",
    "s3c2410_wdt": "google,zuma-wdt",
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read_file(path, limit):
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and 0 < info.st_size <= limit, f"bad file size or type for {path}")
    data = path.read_bytes()
    require(len(data) == info.st_size, f"changed file {path}")
    return data


class Tree:
    def __init__(self, path):
        data = read_file(path, 4 << 20)
        require(data[:4] == b"\xd0\x0d\xfe\xed" and int.from_bytes(data[4:8], "big") == len(data),
                f"bad flattened tree header in {path}")
        self.path = path.absolute()
        self.digest = hashlib.sha256(data).hexdigest()

    def get(self, *args):
        command = ["fdtget", *args[:1], str(self.path), *args[1:]]
        process = subprocess.run(command, text=True, capture_output=True, timeout=5)
        require(process.returncode == 0, f"fdtget failed for {self.path.name} {' '.join(args)}")
        return process.stdout.rstrip("\n")

    def text(self, node, prop, expected):
        require(self.get("-ts", node, prop) == expected, f"wrong {node} {prop}, expected {expected}")

    def cells(self, node, prop, *values):
        got = [int(cell, 16) for cell in self.get("-tx", node, prop).split()]
        require(got == list(values), f"wrong {node} {prop}, got {got}")

    def phandle(self, node):
        value = int(self.get("-tx", node, "phandle"), 16)
        require(0 < value < 0xFFFFFFFF, f"bad phandle on {node}")
        return value


def check_selector(selector):
    tree = Tree(selector)
    tree.cells("/", "board_id", 0x60806)
    tree.cells("/", "board_rev", 0x10000)
    require(sorted(tree.get("-p", "/").split()) == ["board_id", "board_rev"], "extra selector fields")
    require(tree.get("-l", "/") == "fragment@0", "unexpected selector fragments")
    tree.text("/fragment@0", "target-path", "/")
    require(tree.get("-p", "/fragment@0") == "target-path", "unexpected selector target")
    require(tree.get("-l", "/fragment@0") == "__overlay__", "unexpected selector contents")
    for flag in ("-l", "-p"):
        require(not tree.get(flag, "/fragment@0/__overlay__"), "selector must leave the base DTB unchanged")
    return tree.digest


def check_dtb(dtb):
    tree = Tree(dtb)
    tree.text("/", "model", "Google Pixel 9 Pro XL")
    tree.text("/", "compatible", "google,zumapro-komodo google,zumapro")
    tree.text("/chosen", "bootargs", BOOTARGS)
    selectors = {f"A{rev}_{pkg}": (0x9875, 0, rev, mode)
                 for mode, pkg in enumerate(("FOPLP", "IPOP")) for rev in (0, 1)}
    require(sorted(tree.get("-l", "/soc_compatible").split()) == sorted(selectors), "wrong SoC selectors")
    for name, cells in selectors.items():
        for prop, value in zip(("product_id", "major", "minor", "pkg_mode"), cells):
            tree.cells(f"/soc_compatible/{name}", prop, value)
    for node in (
        "/soc/ufs@13200000", "/soc/phy@13204000", "/regulator-ufs-vcc",
        "/soc/syscon@13020000", "/soc/pinctrl@13060000",
        "/soc/display-controller@19470000", "/soc/gpu@1f000000", "/soc/aoc@154b0000",
        "/soc/pcie@12100000", "/soc/pcie@13120000", "/regulator-wlan-reg-on",
        "/soc/pcie@13120000/pcie@0,0/wifi@0,0", "/soc/usi@111d00c0/spi@111d0000/touchscreen@0",
        "/soc/usi@108d00c0/i2c@108d0000/tcpc@25",
    ):
        tree.text(node, "status", "disabled")
    tree.cells("/reserved-memory/framebuffer@fac00000", "reg", 0, 0xFAC00000, 1344 * 2992 * 4)

    usb = "/soc/usb@11210000"
    drd = "/soc/phy@11100000"
    hs = "/soc/phy@11110000"
    pmu = "/soc/system-controller@15460000"
    cmu = "/soc/clock-controller@11000000"
    misc = "/soc/clock-controller@10010000"
    apm = "/soc/clock-controller@15400000"
    acpm = "/firmware/power-management"
    mbox = "/soc/mailbox@15110000"
    sram = "/soc/sram@15700000"
    for node in (usb, drd, hs, cmu, misc, apm, pmu, acpm, mbox, sram, "/soc/clock-controller@26040000"):
        tree.text(node, "status", "okay")
    tree.text(usb, "compatible", "snps,dwc3")
    tree.text(usb, "dr_mode", "peripheral")
    tree.text(usb, "maximum-speed", "high-speed")
    tree.text(usb, "phy-names", "usb2-phy")
    tree.text(usb, "clock-names", "bus_early ref suspend subctl")
    tree.text(drd, "compatible", "google,zumapro-usb32drd-phy google,zuma-usb32drd-phy")
    tree.text(hs, "compatible", "google,zumapro-eusb2-phy samsung,exynos2200-eusb2-phy")
    tree.cells(usb, "phys", tree.phandle(drd), 0)
    tree.cells(drd, "phys", tree.phandle(hs))
    tree.cells(drd, "samsung,pmu-syscon", tree.phandle(pmu))
    hsi0 = tree.phandle(cmu)
    tree.cells(usb, "clocks", hsi0, 21, hsi0, 4, hsi0, 22, hsi0, 20)
    tree.cells(drd, "clocks", hsi0, 20)
    tree.cells(hs, "clocks", hsi0, 10, hsi0, 11, hsi0, 12)
    tree.text(acpm, "compatible", "google,zumapro-acpm-ipc")
    tree.text(acpm + "/thermal-sensor", "compatible", "google,zumapro-acpm-tmu")
    tree.text(acpm + "/pmic-1", "compatible", "samsung,s2mpg14-pmic")
    tree.text(pmu, "compatible", "google,zumapro-pmu google,zuma-pmu")
    tree.text(mbox, "compatible", "google,zumapro-mbox google,gs101-mbox")
    tree.text(sram, "compatible", "mmio-sram")
    tree.cells(mbox, "clocks", tree.phandle(apm), 10)
    tree.cells(sram, "clocks", tree.phandle(apm), 11)
    tree.cells(acpm, "mboxes", tree.phandle(mbox))
    tree.cells(acpm, "shmem", tree.phandle(sram))
    tmu = tree.phandle(acpm + "/thermal-sensor")
    for sensor, cluster in enumerate(("big", "mid", "little")):
        tree.cells(f"/thermal-zones/{cluster}-thermal", "thermal-sensors", tmu, sensor)
    for rail, ldo in (("vdd", "ldo8m"), ("vdda12", "ldo9m")):
        regulator = f"{acpm}/pmic-1/regulators/{ldo}"
        tree.text(regulator, "regulator-name", f"eusb-{rail}")
        tree.cells(hs, f"{rail}-supply", tree.phandle(regulator))
    for cluster, node in enumerate(("/soc/watchdog@10060000", "/soc/watchdog@10070000")):
        tree.text(node, "status", "okay")
        tree.text(node, "compatible", "google,zumapro-wdt google,zuma-wdt")
        tree.cells(node, "samsung,cluster-index", cluster)
        tree.cells(node, "samsung,syscon-phandle", tree.phandle(pmu))
        tree.cells(node, "clocks", tree.phandle(misc), cluster + 3, tree.phandle("/clock-oscclk"))
    return tree.digest


def check_image(image, out=None):
    data = read_file(image, 128 << 20)
    require(data[56:60] == b"ARMd", "expected raw arm64 Image")
    require(f"Linux version {RELEASE} ".encode() in data, "unexpected kernel release")
    require(data.count(b"IKCFG_ST\x1f\x8b") == 1, "missing or duplicate kernel configuration")
    marker = data.index(b"IKCFG_ST\x1f\x8b") + 8
    decoder = zlib.decompressobj(16 + zlib.MAX_WBITS)
    config = decoder.decompress(data[marker:data.index(b"IKCFG_ED", marker)], 4 << 20)
    require(decoder.eof and not decoder.unused_data, "invalid or oversized kernel configuration")
    lines = config.decode("ascii").splitlines()
    values = dict(line.split("=", 1) for line in lines if line.startswith("CONFIG_"))
    for name in BUILTINS:
        require(values.get("CONFIG_" + name) == "y", f"{name} must be built in")
    for name in DISABLED:
        require(values.get("CONFIG_" + name, "n") == "n", f"{name} must be absent")
    for key, value in values.items():
        if re.match(r"CONFIG_(SCSI_UFS.*|PHY_.*_UFS|GS201_AOC.*)$", key):
            require(value not in ("m", "y"), f"unexpected {key}")
    for name in ("EXTRA_FIRMWARE", "INITRAMFS_SOURCE"):
        require(values.get("CONFIG_" + name) == '""', f"nonempty {name}")
    for name in ("SND_ALOOP", "SND_USB_AUDIO", "SND_VIRTIO", "PCIE_GS201", "PHY_ZUMA_PCIE", "BRCMFMAC"):
        require(values.get("CONFIG_" + name) == "m", f"expected a module for {name}")
    if out is not None:
        require(config == read_file(out / ".config", 4 << 20), "embedded configuration mismatch")
        with gzip.open(image.with_suffix(".gz")) as stream:
            require(stream.read(len(data) + 1) == data, "Image.gz mismatch")
    return {"release": RELEASE, "config_sha256": hashlib.sha256(config).hexdigest(),
            "image_sha256": hashlib.sha256(data).hexdigest()}


def check_modules(build):
    out = build / "kernel-out"
    require((out / "include/config/kernel.release").read_text().strip() == RELEASE, "wrong release file")
    builtins = set((out / "modules.builtin").read_text().splitlines())
    for name in ("usb/gadget/libcomposite", "usb/gadget/function/u_ether", "usb/gadget/function/usb_f_ncm",
                 "usb/dwc3/dwc3", "regulator/s2mps11", "usb/dwc3/dwc3-generic-plat"):
        require(f"kernel/drivers/{name}.ko" in builtins, f"missing builtin {name}")
    aliases = set((out / "modules.builtin.modinfo").read_bytes().split(b"\0"))
    for driver, compat in DRIVER_ALIASES.items():
        require(f"{driver}.alias=of:N*T*C{compat}".encode() in aliases, f"missing alias for {compat}")
    root = build / "modules/lib/modules" / RELEASE
    indexed = {line.split(":", 1)[0] for line in (root / "modules.dep").read_text().splitlines()}
    installed = {str(p.relative_to(root)) for p in (root / "kernel").rglob("*.ko")}
    require(installed == indexed and "kernel/sound/drivers/snd-aloop.ko" in indexed,
            "installed modules and modules.dep must agree and include ALSA loopback")
    for name in installed:
        require(f"vermagic={RELEASE} ".encode() in read_file(root / name, 64 << 20),
                f"wrong module release in {name}")
    return len(installed)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, help="Linux build directory with kernel-out and modules")
    parser.add_argument("--dtb", type=Path, help="compiled RAM-only Komodo DTB")
    parser.add_argument("--selector", type=Path, help="raw, empty Komodo MP selector overlay")
    parser.add_argument("--image", type=Path, help="raw Linux Image with embedded config")
    args = parser.parse_args()
    if args.build:
        if args.dtb or args.selector or args.image:
            parser.error("use --build alone")
        out = args.build / "kernel-out"
        args.dtb = out / DTB
        args.selector = args.build / SELECTOR
        args.image = out / "arch/arm64/boot/Image"
    elif not (args.dtb and args.selector):
        parser.error("use --build or provide --dtb and --selector together")
    try:
        report = {"scope": "static checks only", "selector_sha256": check_selector(args.selector),
                  "dtb_sha256": check_dtb(args.dtb)}
        if args.image:
            report.update(check_image(args.image, out if args.build else None))
        if args.build:
            report["module_count"] = check_modules(args.build)
        print(json.dumps(report, indent=2, sort_keys=True))
    except (ValueError, OSError, EOFError, subprocess.TimeoutExpired, zlib.error) as exc:
        parser.exit(1, f"Komodo check failed, {exc}\n")


if __name__ == "__main__":
    main()
