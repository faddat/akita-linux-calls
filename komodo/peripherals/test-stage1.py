#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Offline test of the two incompatible Komodo profiles on disposable copies."""

import argparse
import shutil
import subprocess
import tempfile
from pathlib import Path

import check


def rejected(function, *args):
    try:
        function(*args)
    except ValueError:
        return
    raise AssertionError("accepted a cross-profile or altered artifact")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dtb", type=Path)
    parser.add_argument("selector", type=Path)
    parser.add_argument("image", type=Path)
    parser.add_argument("--base-dtb", type=Path)
    parser.add_argument("--base-image", type=Path)
    args = parser.parse_args()
    check.check_artifacts(args.dtb, args.selector, args.image)
    if args.base_dtb:
        check.profile.check_dtb(args.base_dtb)
        rejected(check.check_dtb, args.base_dtb)
    rejected(check.profile.check_dtb, args.dtb)
    if args.base_image:
        rejected(check.profile.check_image, args.base_image)
    with tempfile.TemporaryDirectory() as tmp:
        candidate = Path(tmp) / "changed"
        subprocess.run(["fdtoverlay", "-i", args.dtb, "-o", candidate, args.selector], check=True)
        check.profile.require(candidate.read_bytes() == args.dtb.read_bytes(), "selector modified DTB")
        touch = "/soc/usi@111d00c0/spi@111d0000/touchscreen@0"
        for node, prop, kind, value in (
            ("/chosen", "bootargs", "s", check.BOOTARGS.replace("stage=1", "stage=2")),
            ("/chosen/framebuffer", "stride", "x", "1000"),
            ("/soc/display-controller@19470000", "status", "s", "disabled"),
            ("/soc/ufs@13200000", "status", "s", "okay"),
            ("/soc/pcie@12100000", "status", "s", "okay"),
            ("/soc/pcie@13120000", "status", "s", "okay"),
            ("/soc/usb@11210000", "dr_mode", "s", "host"),
            ("/soc/usi@108d00c0/i2c@108d0000/charger@69", "status", "s", "okay"),
            (touch, "status", "s", "disabled"),
            (touch, "spi-max-frequency", "x", "0"),
            (touch, "avdd-supply", "x", "0"),
            (touch, "reset-gpios", "x", "0"),
        ):
            shutil.copyfile(args.dtb, candidate)
            subprocess.run(["fdtput", "-t", kind, candidate, node, prop, value], check=True)
            rejected(check.check_dtb, candidate)
        candidate.write_bytes(args.image.read_bytes().replace(check.GUARD, b"X" * len(check.GUARD)))
        rejected(check.check_artifacts, args.dtb, args.selector, candidate)
    print("Passed stage 1 artifacts, empty selector, profile separation and 13 alteration tests")


if __name__ == "__main__":
    main()
