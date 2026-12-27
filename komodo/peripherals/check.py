#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Check only the separate Komodo stage 1 RAM profile, without device access."""

import argparse
import importlib.util
import json
import subprocess
import zlib
from pathlib import Path

RELEASE = "7.3.0-rc6-komodo-ram-stage1-03014b76"
BOOTARGS = ("console=tty0 fbcon=font:TER16x32 gs_decon.stage=1 clk_ignore_unused "
            "pd_ignore_unused rdinit=/init panic=10 mem_sleep_default=s2idle")
DTB_SHA256 = "45c485cf080d5bcf36a274aa54bc62805534a613ecc6e959b56f24c8bedbe71d"
GUARD = b"Komodo requires gs_decon.stage=1\n"


def load_profile():
    # A private module instance keeps the original checker and process globals unchanged.
    file = Path(__file__).resolve().parents[1] / "kernel/check.py"
    spec = importlib.util.spec_from_file_location("komodo_stage1_profile", file)
    profile = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(profile)
    profile.RELEASE = RELEASE
    profile.DISABLED.remove("DRM_GS_DECON")
    profile.BUILTINS.extend((
        "DRM_GS_DECON", "DRM_GS_DSIM_CMD", "DRM_SIMPLEDRM", "INPUT_TOUCHSCREEN",
        "TOUCHSCREEN_SYNAPTICS_TCM_SPI", "SPI_S3C64XX", "EXYNOS_USI",
    ))
    profile.DRIVER_ALIASES.update({
        "gs_decon": "google,zumapro-decon",
        "synaptics_tcm": "syna,s3908",
        "spi_s3c64xx": "google,gs101-spi",
    })
    return profile


profile = load_profile()


def check_dtb(file):
    tree = profile.Tree(file)
    tree.text("/", "model", "Google Pixel 9 Pro XL")
    tree.text("/", "compatible", "google,zumapro-komodo google,zumapro")
    tree.text("/chosen", "bootargs", BOOTARGS)
    for mode, package in enumerate(("FOPLP", "IPOP")):
        for minor in (0, 1):
            soc = f"/soc_compatible/A{minor}_{package}"
            for key, value in zip(("product_id", "major", "minor", "pkg_mode"), (0x9875, 0, minor, mode)):
                tree.cells(soc, key, value)
    i2c = "/soc/usi@108d00c0/i2c@108d0000"
    for node in (
        "/soc/ufs@13200000", "/soc/phy@13204000", "/regulator-ufs-vcc",
        "/soc/syscon@13020000", "/soc/pinctrl@13060000", "/trusty", "/soc/gsa@16490000",
        "/soc/gpu@1f000000", "/soc/aoc@154b0000", "/soc/pcie@12100000", "/soc/pcie@13120000",
        "/soc/phy@12140000", "/soc/phy@13160000", "/soc/usi@155d00c0/serial@155d0000",
        i2c, i2c + "/tcpc@25", i2c + "/charger@69", i2c + "/fuel-gauge@36",
        "/soc/usi@108b00c0/i2c@108b0000/led-controller@63",
        "/soc/usi@10c900c0/i2c@10c90000/haptic-driver@43",
    ):
        tree.text(node, "status", "disabled")

    fb = "/chosen/framebuffer"
    splash = "/reserved-memory/splash@fac00000"
    decon = "/soc/display-controller@19470000"
    tree.text(fb, "compatible", "simple-framebuffer")
    tree.text(fb, "format", "a8r8g8b8")
    for key, value in (("width", 1344), ("height", 2992), ("stride", 1344 * 4)):
        tree.cells(fb, key, value)
    tree.cells(splash, "reg", 0, 0xFAC00000, 1344 * 2992 * 4)
    tree.cells(fb, "memory-region", tree.phandle(splash))
    tree.text(decon, "compatible", "google,zumapro-decon")
    tree.text(decon, "status", "okay")
    tree.text(decon, "memory-region-names", "pool boot-framebuffer")
    tree.cells(decon, "memory-region", tree.phandle("/reserved-memory/display-pool"), tree.phandle(splash))

    acpm = "/firmware/power-management"
    rails = acpm + "/pmic-1/regulators"
    usi = "/soc/usi@111d00c0"
    spi = usi + "/spi@111d0000"
    touch = spi + "/touchscreen@0"
    reset = "/soc/pinctrl@10840000/touch-reset-held-pins"
    usb = "/soc/usb@11210000"
    drd = "/soc/phy@11100000"
    hs = "/soc/phy@11110000"
    for node in (acpm, usi, spi, usb, drd, hs, "/soc/clock-controller@11000000",
                 "/soc/watchdog@10060000", "/soc/watchdog@10070000", "/soc/pinctrl@15060000",
                 "/soc/pinctrl@10840000", "/soc/mailbox@15110000", "/soc/sram@15700000"):
        tree.text(node, "status", "okay")
    tree.cells(usi, "pinctrl-0", tree.phandle(reset))
    tree.text(reset, "samsung,pins", "gpp1-1")
    tree.cells(reset, "samsung,pin-val", 0)
    tree.text(touch, "compatible", "syna,s3908")
    tree.cells(touch, "spi-max-frequency", 10000000)
    tree.cells(touch, "reset-gpios", tree.phandle("/soc/pinctrl@10840000/gpp1-gpio-bank"), 1, 1)
    tree.cells(touch, "interrupt-parent", tree.phandle("/soc/pinctrl@15060000/gpn0-gpio-bank"))
    tree.cells(touch, "interrupts", 0, 8)
    for rail, supply, uv in (("ldo4m", "avdd", 3300000), ("ldo25m", "vdd", 1800000)):
        regulator = f"{rails}/{rail}"
        tree.cells(touch, f"{supply}-supply", tree.phandle(regulator))
        for level in ("min", "max"):
            tree.cells(regulator, f"regulator-{level}-microvolt", uv)

    tree.text(usb, "compatible", "snps,dwc3")
    tree.text(usb, "dr_mode", "peripheral")
    tree.text(usb, "maximum-speed", "high-speed")
    tree.text(usb, "clock-names", "bus_early ref suspend subctl")
    tree.cells(usb, "phys", tree.phandle(drd), 0)
    tree.cells(drd, "phys", tree.phandle(hs))
    tree.cells(hs, "vdd-supply", tree.phandle(rails + "/ldo8m"))
    tree.cells(hs, "vdda12-supply", tree.phandle(rails + "/ldo9m"))
    # This separate profile permits only the pinned tree. In particular, no
    # extra radio, DSI command, storage or charger overlays are admitted.
    profile.require(tree.digest == DTB_SHA256, "wrong Komodo stage 1 device tree digest")
    return tree.digest


def check_artifacts(dtb, selector, image, build=None):
    report = {"scope": "offline Komodo stage 1", "selector_sha256": profile.check_selector(selector),
              "dtb_sha256": check_dtb(dtb)}
    out = build / "kernel-out" if build else None
    report.update(profile.check_image(image, out))
    profile.require(GUARD in image.read_bytes(), "missing stage 1 probe guard")
    if build:
        report["module_count"] = profile.check_modules(build)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("build", "dtb", "selector", "image"):
        parser.add_argument("--" + flag, type=Path)
    args = parser.parse_args()
    if args.build:
        if args.dtb or args.selector or args.image:
            parser.error("use --build alone")
        args.dtb = args.build / "kernel-out" / profile.DTB
        args.selector = args.build / profile.SELECTOR
        args.image = args.build / "kernel-out/arch/arm64/boot/Image"
    elif not all((args.dtb, args.selector, args.image)):
        parser.error("provide --build or all of --dtb, --selector and --image")
    try:
        report = check_artifacts(args.dtb, args.selector, args.image, args.build)
    except (ValueError, OSError, EOFError, subprocess.TimeoutExpired, zlib.error) as exc:
        parser.exit(1, f"Komodo stage 1 check failed, {exc}\n")
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
