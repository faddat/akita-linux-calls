#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Exercise real RAM kernel artifacts using only temporary copies."""

import argparse
import gzip
import shutil
import subprocess
import tempfile
from pathlib import Path

import check


def reject(fn, path, expected):
    try:
        fn(path)
    except ValueError as exc:
        if expected in str(exc):
            return
        raise
    raise AssertionError(f"did not reject changed {expected}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dtb", type=Path)
    parser.add_argument("selector", type=Path)
    parser.add_argument("image", type=Path)
    args = parser.parse_args()
    check.check_dtb(args.dtb)
    check.check_selector(args.selector)
    check.check_image(args.image)
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp) / "changed"
        subprocess.run(["fdtoverlay", "-i", args.dtb, "-o", copy, args.selector], check=True)
        check.require(copy.read_bytes() == args.dtb.read_bytes(), "selector changed the board tree")
        for node, prop, kind, value in (
            ("/", "compatible", "s", "google,zumapro-tegu"),
            ("/soc_compatible/A1_IPOP", "pkg_mode", "x", "0"),
            ("/soc/ufs@13200000", "status", "s", "okay"),
            ("/regulator-ufs-vcc", "status", "s", "okay"),
            ("/soc/usb@11210000", "dr_mode", "s", "host"),
            ("/soc/phy@11110000", "vdd-supply", "x", "0"),
            ("/soc/watchdog@10070000", "status", "s", "disabled"),
            ("/thermal-zones/big-thermal", "thermal-sensors", "x", "0"),
        ):
            shutil.copyfile(args.dtb, copy)
            subprocess.run(["fdtput", "-t", kind, copy, node, prop, value], check=True)
            reject(check.check_dtb, copy, prop)
        shutil.copyfile(args.selector, copy)
        subprocess.run(["fdtput", "-tx", copy, "/", "board_id", "60805"], check=True)
        reject(check.check_selector, copy, "board_id")
        shutil.copyfile(args.selector, copy)
        subprocess.run(["fdtput", "-ts", copy, "/fragment@0/__overlay__", "status", "okay"], check=True)
        reject(check.check_selector, copy, "selector must leave")
        data = args.image.read_bytes()
        start = data.index(b"IKCFG_ST\x1f\x8b") + 8
        end = data.index(b"IKCFG_ED", start)
        config = gzip.decompress(data[start:end])
        for change in (b"CONFIG_SCSI_UFSHCD=m", b"CONFIG_USB_CONFIGFS_NCM=m", b'CONFIG_EXTRA_FIRMWARE="blob"'):
            changed = gzip.compress(config + b"\n" + change + b"\n")
            copy.write_bytes(data[:start] + changed + data[end:])
            reject(check.check_image, copy, change.split(b"=")[0][7:].decode())
    print("Passed original artifacts, empty overlay and 13 rejection cases")


if __name__ == "__main__":
    main()
