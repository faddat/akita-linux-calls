#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Verify a Husky RAM build or copied boot artifacts. Requires fdtget."""

import argparse
import gzip
import hashlib
import json
import re
import stat
import subprocess
import zlib
from pathlib import Path

RELEASE = "7.3.0-rc6-husky-ram-03014b76"
BOOT = Path("arch/arm64/boot")
BOARD = BOOT / "dts/exynos/google"
DTB = BOARD / "zuma-husky.dtb"
HK3 = BOARD / "zuma-husky-hk3.dtb"
SELECTOR = "husky-m1-overlay.dtbo"
BOOTARGS = (
    "console=tty0 fbcon=font:TER16x32 reboot=warm panic=10 softlockup_panic=1 "
    "nmi_watchdog=panic sysctl.kernel.panic_on_rcu_stall=1 clk_ignore_unused "
    "pd_ignore_unused rdinit=/init mem_sleep_default=s2idle"
)
# Pinned dtc and source, including every reserved-memory region and disabled node.
DTB_HASH = "8b4b006d3b9d98ddb793b6aaf46c28e4b837520d1fd7d30ab670bd24b4231e19"
HK3_HASH = "882304ae1724f351aa49b850ea67d456329c76296adddeeb1fd72dd924b63d89"
SELECTOR_HASH = "25a71972701d8012ed54de92ef3b479f310fbace457a46957da297b701a2ce1c"

BUILTINS = """
ARM64 ARCH_EXYNOS IKCONFIG BOOT_CONFIG BLK_DEV_INITRD RD_GZIP RD_LZ4 RD_ZSTD
DEVTMPFS BLK_DEV_LOOP SQUASHFS SQUASHFS_XZ SQUASHFS_ZSTD SQUASHFS_XATTR
OVERLAY_FS TMPFS TMPFS_XATTR VIRTIO VIRTIO_BLK VIRTIO_NET VIRTIO_MMIO
VIRTIO_PCI VIRTIO_INPUT VIRTIO_CONSOLE HW_RANDOM_VIRTIO SERIAL_AMBA_PL011_CONSOLE
9P_FS NET_9P_VIRTIO DRM_VIRTIO_GPU DRM_SIMPLEDRM DRM_FBDEV_EMULATION
FRAMEBUFFER_CONSOLE INPUT_EVDEV SPI_S3C64XX EXYNOS_USI
NET INET NETDEVICES USB_GADGET USB_DWC3 USB_DWC3_DUAL_ROLE USB_DWC3_GENERIC_PLAT
CONFIGFS_FS USB_CONFIGFS USB_CONFIGFS_NCM USB_LIBCOMPOSITE USB_U_ETHER USB_F_NCM
PHY_EXYNOS5_USBDRD PHY_SNPS_EUSB2 COMMON_CLK_SAMSUNG EXYNOS_PMU MFD_SYSCON
EXYNOS_MBOX SRAM EXYNOS_ACPM_PROTOCOL EXYNOS_ACPM_CLK GS101_ACPM_THERMAL
MFD_SEC_ACPM REGULATOR_S2MPS11 THERMAL CPU_FREQ_THERMAL CPUFREQ_DT
SOFTLOCKUP_DETECTOR HARDLOCKUP_DETECTOR WATCHDOG S3C2410_WATCHDOG
""".split()
MODULES = """
SND_ALOOP SND_DUMMY SND_USB_AUDIO SND_VIRTIO PCIE_GS201 PHY_ZUMA_PCIE BRCMFMAC
TOUCHSCREEN_SALIXP DRM_GS_DECON DRM_GS_DSIM_CMD DRM_PANEL_GOOGLE_HK3
""".split()
EXCLUDED = re.compile(
    r"SCSI_UFS.*|PHY_.*_UFS|BLK_DEV_BSG|CHR_DEV_SG|GS201_AOC.*|EXYNOS_MODEM_IF|"
    r"PCIE_GS201_CP|EXYNOS_GNSS_IF_SPI|TRUSTY|GOOGLE_GSA|.*MAX777(59|79)|"
    r"TYPEC_TCPCI_MAXIM|CMDLINE_FORCE|LOCALVERSION_AUTO"
)


def require(ok, message):
    if not ok:
        raise ValueError(message)


def read_file(path, limit):
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and 0 < info.st_size <= limit, f"bad file type or size at {path}")
    data = path.read_bytes()
    require(len(data) == info.st_size, f"file changed while reading {path}")
    return data


def digest(data):
    return hashlib.sha256(data).hexdigest()


class Tree:
    """Use the host's libfdt tools. Check complete bytes as well as key properties."""

    def __init__(self, path):
        data = read_file(path, 4 << 20)
        require(data[:4] == b"\xd0\x0d\xfe\xed" and int.from_bytes(data[4:8], "big") == len(data),
                f"invalid flattened tree {path}")
        self.path = path.absolute()
        self.digest = digest(data)

    def get(self, flag, *args):
        result = subprocess.run(["fdtget", flag, str(self.path), *args], capture_output=True,
                                text=True, timeout=5)
        require(result.returncode == 0, f"cannot read {' '.join(args)} in {self.path.name}")
        return result.stdout.rstrip("\n")

    def text(self, node, prop, value):
        require(self.get("-ts", node, prop) == value, f"wrong {node} {prop}")

    def cells(self, node, prop, *values):
        numbers = tuple(int(x, 16) for x in self.get("-tx", node, prop).split())
        require(numbers == values, f"wrong {node} {prop}")

    def ref(self, node):
        value = int(self.get("-tx", node, "phandle"), 16)
        require(0 < value < 0xFFFFFFFF, f"bad phandle on {node}")
        return value


def check_selector(path):
    tree = Tree(path)
    tree.cells("/", "board_id", 0x40206)
    tree.cells("/", "board_rev", 0x10000)
    tree.text("/fragment@0", "target-path", "/")
    for flag in ("-p", "-l"):
        require(not tree.get(flag, "/fragment@0/__overlay__"), "selector must leave the DTB unchanged")
    require(tree.digest == SELECTOR_HASH, "unexpected MP selector bytes")
    return tree.digest


def check_dtb(path, hk3=False):
    tree = Tree(path)
    tree.text("/", "model", "Google Pixel 8 Pro")
    tree.text("/", "compatible", "google,zuma-husky google,zuma")
    tree.text("/chosen", "bootargs", BOOTARGS)
    require(tree.get("-l", "/soc_compatible").split() == ["B0_FOPLP", "B1_FOPLP"], "wrong SoC list")
    for rev in (0, 1):
        node = f"/soc_compatible/B{rev}_FOPLP"
        for prop, value in (("product_id", 0x9865), ("major", 1), ("minor", rev), ("pkg_mode", 0)):
            tree.cells(node, prop, value)

    charger_bus = "/soc@0/usi@10cb00c0/i2c@10cb0000"
    for node in (
        "/soc@0/ufs@13200000", "/soc@0/phy@13204000", "/regulator-ufs-vcc",
        "/soc@0/syscon@13020000", "/soc@0/pinctrl@13060000",
        "/soc@0/pcie@13120000", "/soc@0/phy@13160000", "/regulator-wlan",
        "/soc@0/pcie@13120000/pcie@0,0/wifi@0,0",
        "/soc@0/usi@155d00c0/serial@155d0000/bluetooth",
        "/soc@0/usi@111e00c0/spi@111e0000/gnss@0", "/soc@0/usi@10c800c0/i2c@10c80000/nfc@8",
        "/soc@0/gpu@1f000000", "/soc@0/usi@10c900c0/i2c@10c90000/eeprom@50",
        charger_bus, charger_bus + "/usb-typec@25", charger_bus + "/fuel-gauge@36", charger_bus + "/pmic@66",
    ):
        tree.text(node, "status", "disabled")
    check_usb_and_thermal(tree)
    check_display(tree, hk3)
    require(tree.digest == (HK3_HASH if hk3 else DTB_HASH), "unexpected Husky DTB bytes")
    return tree.digest


def check_usb_and_thermal(tree):
    usb = "/soc@0/usb@11210000"
    drd = "/soc@0/phy@11100000"
    hs = "/soc@0/phy@11110000"
    pmu = "/soc@0/system-controller@15460000"
    for node in (usb, drd, hs):
        tree.text(node, "status", "okay")
    tree.text(usb, "compatible", "snps,dwc3")
    tree.text(usb, "dr_mode", "peripheral")
    tree.text(usb, "maximum-speed", "high-speed")
    tree.text(usb, "phy-names", "usb2-phy")
    tree.text(drd, "compatible", "google,zuma-usb32drd-phy")
    tree.text(hs, "compatible", "google,zuma-eusb2-phy samsung,exynos2200-eusb2-phy")
    tree.cells(usb, "phys", tree.ref(drd), 0)
    tree.cells(drd, "phys", tree.ref(hs))
    tree.cells(drd, "samsung,pmu-syscon", tree.ref(pmu))
    clock = tree.ref("/clock-usb-stub")
    tree.cells("/clock-usb-stub", "clock-frequency", 19_200_000)
    tree.cells(drd, "clocks", clock)
    tree.cells(hs, "clocks", clock, clock, clock)
    tree.text(pmu, "compatible", "google,zuma-pmu")
    acpm = "/firmware/power-management"
    mbox = "/soc@0/mailbox@15110000"
    sram = "/soc@0/sram@15700000"
    apm = tree.ref("/soc@0/clock-controller@15400000")
    tree.text(acpm, "compatible", "google,zuma-acpm-ipc")
    tree.text(acpm + "/thermal-sensor", "compatible", "google,zuma-acpm-tmu")
    tree.text(mbox, "compatible", "google,zuma-mbox google,gs101-mbox")
    tree.text(sram, "compatible", "mmio-sram")
    tree.cells(mbox, "clocks", apm, 9)
    tree.cells(sram, "clocks", apm, 10)
    tree.cells(acpm, "mboxes", tree.ref(mbox))
    tree.cells(acpm, "shmem", tree.ref(sram))
    tmu = tree.ref(acpm + "/thermal-sensor")
    for sensor, (cluster, cpu) in enumerate((("big", "800"), ("mid", "400"), ("little", "0"))):
        zone = f"/thermal-zones/{cluster}-thermal"
        tree.cells(zone, "thermal-sensors", tmu, sensor)
        tree.cells(zone + f"/trips/{cluster}-crit", "temperature", 105_000)
        tree.cells(zone + "/cooling-maps/map0", "cooling-device", tree.ref("/cpus/cpu@" + cpu),
                   0xFFFFFFFF, 0xFFFFFFFF)
    wdt = tree.ref("/clock-wdt-stub")
    for index, node in enumerate(("/soc@0/watchdog@10060000", "/soc@0/watchdog@10070000")):
        tree.text(node, "compatible", "google,zuma-wdt")
        tree.cells(node, "samsung,cluster-index", index)
        tree.cells(node, "samsung,syscon-phandle", tree.ref(pmu))
        tree.cells(node, "clocks", wdt, wdt)


def check_display(tree, hk3):
    fb = "/chosen/framebuffer"
    splash = "/reserved-memory/splash@fac00000"
    tree.text(fb, "compatible", "simple-framebuffer")
    tree.text(fb, "format", "a8r8g8b8")
    tree.cells(fb, "width", 1344)
    tree.cells(fb, "height", 2992)
    tree.cells(fb, "stride", 1344 * 4)
    tree.cells(fb, "memory-region", tree.ref(splash))
    tree.cells(splash, "reg", 0, 0xFAC00000, 1344 * 2992 * 4)
    tree.cells(splash, "no-map")
    decon = "/soc@0/display-controller@19470000"
    dsi = "/soc@0/dsi@19440000"
    spi = "/soc@0/usi@111d00c0/spi@111d0000"
    touch = spi + "/touchscreen@0"
    pmic = "/firmware/power-management/pmic-1"
    for node in (decon, dsi, spi):
        tree.text(node, "status", "okay" if hk3 else "disabled")
    if not hk3:
        for node in (dsi + "/panel@0", touch, pmic):
            tree.text(node, "status", "disabled")
        require("display-pool" not in tree.get("-l", "/reserved-memory").split(), "unexpected display pool")
        return
    pool = "/reserved-memory/display-pool"
    tree.cells(pool, "size", 0x4000000)
    tree.cells(pool, "alloc-ranges", 0, 0xC4000000, 0x10000000)
    tree.cells(decon, "memory-region", tree.ref(pool), tree.ref(splash))
    tree.text(dsi + "/panel@0", "compatible", "google,hk3")
    tree.cells(decon + "/port/endpoint", "remote-endpoint", tree.ref(dsi + "/port/endpoint"))
    tree.cells(dsi + "/port/endpoint", "remote-endpoint", tree.ref(decon + "/port/endpoint"))
    tree.text(touch, "compatible", "st,salixp")
    tree.cells(touch, "spi-max-frequency", 10_000_000)
    tree.cells(touch, "touchscreen-size-x", 1344)
    tree.cells(touch, "touchscreen-size-y", 2992)
    tree.text(pmic, "compatible", "samsung,s2mpg14-pmic")
    tree.cells(touch, "avdd-supply", tree.ref(pmic + "/regulators/ldo4m"))
    tree.cells(touch, "vdd-supply", tree.ref(pmic + "/regulators/ldo25m"))


def check_config(config):
    values = {}
    for line in config.decode("ascii").splitlines():
        if line.startswith("CONFIG_"):
            name, value = line[7:].split("=", 1)
            require(name not in values, f"duplicate {name}")
            values[name] = value
            if EXCLUDED.fullmatch(name):
                require(value == "n", f"unexpected {name}")
    for name in BUILTINS:
        require(values.get(name) == "y", f"{name} must be built in")
    for name in MODULES:
        require(values.get(name) == "m", f"expected a module for {name}")
    for name in ("EXTRA_FIRMWARE", "INITRAMFS_SOURCE", "CMDLINE"):
        require(values.get(name) == '""', f"nonempty {name}")
    require(values.get("LOCALVERSION") == '"-husky-ram-03014b76"', "wrong LOCALVERSION")


def check_image(image, out=None):
    data = read_file(image, 128 << 20)
    require(data[56:60] == b"ARMd", "expected raw arm64 Image")
    require(f"Linux version {RELEASE} ".encode() in data, "unexpected kernel release")
    marker = b"IKCFG_ST\x1f\x8b"
    require(data.count(marker) == 1, "missing or duplicate kernel configuration")
    start = data.index(marker) + 8
    decoder = zlib.decompressobj(16 + zlib.MAX_WBITS)
    config = decoder.decompress(data[start:data.index(b"IKCFG_ED", start)], 4 << 20)
    require(decoder.eof and not decoder.unused_data, "invalid or oversized kernel configuration")
    check_config(config)
    if out is not None:
        require(config == read_file(out / ".config", 4 << 20), "embedded configuration mismatch")
        with gzip.open(image.with_suffix(".gz")) as stream:
            require(stream.read(len(data) + 1) == data, "Image.gz mismatch")
    return {"release": RELEASE, "config_sha256": digest(config), "image_sha256": digest(data)}


def check_modules(build):
    out = build / "kernel-out"
    require((out / "include/config/kernel.release").read_text().strip() == RELEASE, "wrong release file")
    builtins = set((out / "modules.builtin").read_text().splitlines())
    for name in ("usb/gadget/libcomposite", "usb/gadget/function/u_ether", "usb/gadget/function/usb_f_ncm",
                 "usb/dwc3/dwc3", "regulator/s2mps11", "usb/dwc3/dwc3-generic-plat", "clk/samsung/clk-acpm",
                 "cpufreq/cpufreq-dt", "phy/samsung/phy-exynos5-usbdrd", "phy/phy-snps-eusb2"):
        require(f"kernel/drivers/{name}.ko" in builtins, f"missing builtin {name}")
    aliases = set((out / "modules.builtin.modinfo").read_bytes().split(b"\0"))
    for driver, compat in (
        ("dwc3", "snps,dwc3"), ("phy_exynos5_usbdrd", "google,zuma-usb32drd-phy"),
        ("phy_snps_eusb2", "samsung,exynos2200-eusb2-phy"), ("acpm_protocol", "google,zuma-acpm-ipc"),
        ("exynos_mailbox", "google,gs101-mbox"), ("gs101_acpm_tmu", "google,zuma-acpm-tmu"),
        ("s3c2410_wdt", "google,zuma-wdt"), ("sec_acpm", "samsung,s2mpg14-pmic"),
        ("spi_s3c64xx", "google,zuma-spi"),
    ):
        require(f"{driver}.alias=of:N*T*C{compat}".encode() in aliases, f"missing alias for {compat}")
    root = build / "modules/lib/modules" / RELEASE
    indexed = {line.split(":", 1)[0] for line in (root / "modules.dep").read_text().splitlines()}
    installed = {str(p.relative_to(root)) for p in (root / "kernel").rglob("*.ko")}
    expected = set((root / "modules.order").read_text().splitlines())
    require(installed == indexed == expected and "kernel/sound/drivers/snd-aloop.ko" in installed,
            "installed modules, modules.dep and modules.order disagree or ALSA loopback missing")
    modaliases = set((root / "modules.alias").read_text().splitlines())
    for driver, compat in (("gs_decon", "google,zuma-decon"), ("gs_dsim_cmd", "google,gs201-dsim"),
                           ("panel_google_hk3", "google,hk3"), ("salixp", "st,salixp")):
        require(f"alias of:N*T*C{compat} {driver}" in modaliases, f"missing module alias for {compat}")
    for name in installed:
        require(f"vermagic={RELEASE} ".encode() in read_file(root / name, 64 << 20),
                f"wrong module release in {name}")
    return len(installed)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, help="complete build tree including the separate HK3 candidate")
    parser.add_argument("--dtb", type=Path, help="default Husky DTB only")
    parser.add_argument("--selector", type=Path, help="raw Husky MP selector overlay")
    parser.add_argument("--image", type=Path, help="uncompressed arm64 Image")
    args = parser.parse_args()
    out = None
    if args.build:
        if args.dtb or args.selector or args.image:
            parser.error("use --build alone")
        out = args.build / "kernel-out"
        args.dtb = out / DTB
        args.selector = args.build / SELECTOR
        args.image = out / BOOT / "Image"
    elif not (args.dtb and args.selector and args.image):
        parser.error("use --build or provide --dtb, --selector and --image together")
    try:
        report = {"scope": "static checks only", "selector_sha256": check_selector(args.selector),
                  "dtb_sha256": check_dtb(args.dtb)}
        report.update(check_image(args.image, out))
        if args.build:
            report["hk3_candidate_sha256"] = check_dtb(out / HK3, hk3=True)
            report["module_count"] = check_modules(args.build)
        print(json.dumps(report, indent=2, sort_keys=True))
    except (ValueError, OSError, EOFError, subprocess.TimeoutExpired, zlib.error) as exc:
        parser.exit(1, f"Husky check failed, {exc}\n")


if __name__ == "__main__":
    main()
