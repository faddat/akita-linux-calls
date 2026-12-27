#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Check original artifacts, empty overlay behavior and modified copies."""

import argparse
import gzip
import shutil
import subprocess
import tempfile
from pathlib import Path

import check


def rejected(function, path, expected):
    try:
        function(path)
    except ValueError as exc:
        if expected in str(exc):
            return
        raise
    raise AssertionError(f"accepted a change to {expected}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dtb", type=Path)
    parser.add_argument("selector", type=Path)
    parser.add_argument("image", type=Path)
    parser.add_argument("--hk3", type=Path, help="verify the isolated display candidate as well")
    args = parser.parse_args()
    check.check_dtb(args.dtb)
    check.check_selector(args.selector)
    check.check_image(args.image)
    count = 0

    def candidate(path):
        return check.check_dtb(path, hk3=True)

    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp) / "modified"
        for original in (args.dtb, args.hk3):
            if original:
                subprocess.run(["fdtoverlay", "-i", original, "-o", copy, args.selector], check=True)
                check.require(copy.read_bytes() == original.read_bytes(), "selector changed the board tree")
        if args.hk3:
            candidate(args.hk3)
            rejected(check.check_dtb, args.hk3, "status")
            rejected(candidate, args.dtb, "status")
            count += 2

        for node, prop, kind, value in (
            ("/", "compatible", "s", "google,zuma-akita"),
            ("/chosen", "bootargs", "s", "rdinit=/bin/sh"),
            ("/soc_compatible/B0_FOPLP", "product_id", "x", "9875"),
            ("/soc_compatible/B1_FOPLP", "pkg_mode", "x", "1"),
            ("/soc@0/ufs@13200000", "status", "s", "okay"),
            ("/regulator-ufs-vcc", "status", "s", "okay"),
            ("/soc@0/pcie@13120000", "status", "s", "okay"),
            ("/soc@0/usi@10cb00c0/i2c@10cb0000/fuel-gauge@36", "status", "s", "okay"),
            ("/soc@0/usb@11210000", "dr_mode", "s", "host"),
            ("/soc@0/phy@11100000", "phys", "x", "0"),
            ("/thermal-zones/mid-thermal", "thermal-sensors", "x", "0"),
            ("/soc@0/watchdog@10060000", "samsung,cluster-index", "x", "1"),
            ("/chosen/framebuffer", "stride", "x", "0"),
            ("/soc@0/dsi@19440000", "status", "s", "okay"),
        ):
            shutil.copyfile(args.dtb, copy)
            subprocess.run(["fdtput", "-t", kind, copy, node, prop, value], check=True)
            rejected(check.check_dtb, copy, prop)
            count += 1
        for prop, value in (("board_id", "60806"), ("board_rev", "10001")):
            shutil.copyfile(args.selector, copy)
            subprocess.run(["fdtput", "-tx", copy, "/", prop, value], check=True)
            rejected(check.check_selector, copy, prop)
            count += 1
        shutil.copyfile(args.selector, copy)
        subprocess.run(["fdtput", "-ts", copy, "/fragment@0/__overlay__", "status", "okay"], check=True)
        rejected(check.check_selector, copy, "selector must leave")
        count += 1

        data = args.image.read_bytes()
        copy.write_bytes(data.replace(check.RELEASE.encode(), b"another-kernel"))
        rejected(check.check_image, copy, "kernel release")
        count += 1
        start = data.index(b"IKCFG_ST\x1f\x8b") + 8
        end = data.index(b"IKCFG_ED", start)
        config = gzip.decompress(data[start:end])
        for key, value in (
            ("SCSI_UFSHCD", "m"), ("USB_CONFIGFS_NCM", "m"), ("EXTRA_FIRMWARE", '"blob"'),
            ("MFD_MAX77759", "m"), ("GS101_ACPM_THERMAL", "m"), ("VIRTIO_NET", "n"),
            ("PCIE_GS201_CP", "m"), ("PHY_SNPS_EUSB2", "m"),
        ):
            prefix = f"CONFIG_{key}=".encode()
            lines = [line for line in config.splitlines() if not line.startswith(prefix)]
            changed = gzip.compress(b"\n".join(lines + [prefix + value.encode()]) + b"\n")
            copy.write_bytes(data[:start] + changed + data[end:])
            rejected(check.check_image, copy, key)
            count += 1
    print(f"Passed original artifacts, empty overlay and {count} rejection cases")


if __name__ == "__main__":
    main()
