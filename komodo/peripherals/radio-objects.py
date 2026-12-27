#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Compile BCM4390 objects only. No DTB, kernel, modules, firmware or radio activation."""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path

HEAD = "a430cb5da0bb7cdd65a42c6a73a6e7dfc8afc2a4"
BRCM = "drivers/net/wireless/broadcom/brcm80211/"
WIFI = BRCM + "brcmfmac/"
SOURCES = {
    "drivers/bluetooth/hci_bcm.c": "0e4f210368d23caa1533324fc4ae1b3cb21cbb65afc29812c45f108d27e62b4b",
    WIFI + "cfg80211.c": "3c6ae5c76adb666393721e6843d916bd9f34ac5611d380a1a050b04bad21b8ed",
    WIFI + "chip.c": "44193d665b4092d2b7e0d7d628bbd58c120856a1edc12e759e6b8b50bf755bf7",
    WIFI + "feature.c": "07df5d8e5a02f55cd75f4526ea625933c64904c65cbe6c19ca08e7b83a7f22cd",
    WIFI + "fwil_types.h": "2138daec7c64ff6dcc316b026b1512f12aa911b607fb70638d65d347c9cb60a1",
    WIFI + "pcie.c": "1ba8164d2e289a735e349d6d68f179f2beb8684ac2faf4ad176259729fa96ede",
    BRCM + "include/brcm_hw_ids.h": "6276ac4d10c9ad4b045c38dc5425ef7cbdc8e0aec6096fbda102af80b1706744",
    "arch/arm64/boot/dts/exynos/google/zumapro-komodo.dts":
        "f220d2a4362fc4028e9ff2bb93bd5147a31cc7a93658ed1a7ea312f3809eab03",
}


def require(condition, message):
    if not condition:
        raise SystemExit(message)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compile-only", action="store_true", required=True)
    parser.add_argument("--linux", type=Path, required=True, help="unmodified 03014b76 kernel sources")
    parser.add_argument("--stage1", type=Path, required=True, help="completed stage 1 build")
    parser.add_argument("--out", type=Path, required=True, help="new directory for temporary objects")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--inputs", type=Path, help="directory of pinned radio-*.c, *.h and *.dts")
    group.add_argument("--download-sources", action="store_true")
    args = parser.parse_args()
    require(os.geteuid() != 0 and os.uname().machine == "aarch64", "use the unprivileged arm64 builder")
    linux = args.linux.resolve()
    out = args.out.resolve()
    require(not out.is_relative_to(linux), "choose a fresh output outside the kernel sources")
    out.mkdir(mode=0o700)
    inputs = out / "inputs"
    inputs.mkdir()
    objects = []
    overlay = []
    for name, sha in SOURCES.items():
        path = inputs / ("radio-" + Path(name).name)
        if args.inputs:
            shutil.copyfile(args.inputs / path.name, path)
        else:
            url = f"https://raw.githubusercontent.com/marksikorsky/linux-omamobile/{HEAD}/{name}"
            subprocess.run(["curl", "-fsSL", "--proto", "=https", "--proto-redir", "=https",
                            "--retry", "3", "-o", path, url], check=True)
        require(hashlib.sha256(path.read_bytes()).hexdigest() == sha, f"wrong digest for {name}")
        if name.endswith(".dts"):
            # Reference only. Never build or apply the radio-enabled device tree.
            board = path.read_text()
            for field in ('"pci14e4,4438"', '"google,zumapro-komodo"', 'memory-region = <&wifi_dma_pool>',
                          'gpio = <&gph3 4 GPIO_ACTIVE_HIGH>', 'startup-delay-us = <150000>',
                          '"brcm,bcm4390-bt"', 'max-speed = <3000000>'):
                require(field in board, f"missing board property {field}")
            continue
        overlay.append({"type": "file", "name": str(linux / name), "external-contents": str(path)})
        if name.endswith(".c"):
            objects.append(name[:-1] + "o")
    vfs = out / "sources.json"
    vfs.write_text(json.dumps({"version": 0, "use-external-names": False, "roots": overlay}))
    config = args.stage1 / "kernel-out/.config"
    require('CONFIG_LOCALVERSION="-komodo-ram-stage1-03014b76"' in config.read_text(),
            "expected the stage 1 kernel configuration")
    shutil.copyfile(config, out / ".config")
    env = dict(os.environ, ARCH="arm64", LLVM="1", TMPDIR=str(out), KCONFIG_NOTIMESTAMP="1")
    make = ["make", "-C", linux, f"O={out}", "-j5"]
    subprocess.run(make + ["olddefconfig"], env=env, check=True)
    subprocess.run(make + ["W=1", f"KCFLAGS=-ivfsoverlay {vfs}", *objects], env=env, check=True)
    for obj in objects:
        data = (out / obj).read_bytes()
        require(data.startswith(b"\x7fELF") and data[18:20] == b"\xb7\0", f"bad ARM64 object {obj}")
    for rev in ("a0", "b0", "b1"):
        require(f"brcmfmac4390{rev}-pcie".encode() in (out / WIFI / "pcie.o").read_bytes(),
                f"missing revision {rev}")
    require(b"brcm,bcm4390-bt" in (out / "drivers/bluetooth/hci_bcm.o").read_bytes(), "wrong BT object")
    require(not any(out.rglob("*.ko")) and not any(out.rglob("*.dtb")), "unexpected deployable output")
    print("Five ARM64 objects verified. Radio support excluded from both RAM kernels.")


if __name__ == "__main__":
    main()
