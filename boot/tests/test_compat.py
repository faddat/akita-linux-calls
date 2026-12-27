# SPDX-License-Identifier: GPL-2.0-only
"""Synthetic Akita handoff fixtures. No factory data, keys or hardware."""

from __future__ import annotations

import gzip
import shutil
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path

from boot.compat import handoff


def image(*, change: str = "", flags: int = 10) -> bytes:
    config = "".join(f"CONFIG_{key}=y\n" for key in handoff.BUILTINS)
    config = config.replace("CONFIG_BOOT_CONFIG=y", change or "CONFIG_BOOT_CONFIG=y")
    kernel = bytearray(64)
    kernel[56:60] = b"ARM\x64"
    struct.pack_into("<3Q", kernel, 8, 0, 4096, flags)
    return bytes(kernel) + b"IKCFG_ST" + gzip.compress(config.encode(), mtime=0) + b"IKCFG_ED"


def android(payload: bytes, *, init: bool) -> bytes:
    block = bytearray(4096)
    kernel, ramdisk, version = (0, len(payload), 1) if init else (len(payload), 0, 0)
    struct.pack_into("<8s4I16xI", block, 0, b"ANDROID!", kernel, ramdisk, version, 1584, 4)
    return bytes(block) + payload.ljust(4096, b"\0")


def vendor(payload: bytes, *, dtb: bytes = b"", kind: int = 1) -> bytes:
    block = bytearray(4096)
    struct.pack_into("<8sII8xI", block, 0, b"VNDRBOOT", 4, 2048, len(payload))
    if not dtb:
        block[28:28 + len(handoff.VENDOR_ARGS)] = handoff.VENDOR_ARGS
    struct.pack_into("<II8x4I", block, 2096, 2128, len(dtb), 108, 1, 108, 0)
    table = struct.pack("<III", len(payload), 0, kind)
    tree = dtb.ljust(2048, b"\0") if dtb else b""
    return bytes(block) + payload.ljust(2048, b"\0") + tree + table.ljust(2048, b"\0")


def tree(extra: str = "", bank: str = "0x80000000") -> bytes:
    dts = f"""/dts-v1/;
    / {{
        compatible = "google,zuma-akita", "google,zuma";
        #address-cells = <2>;
        #size-cells = <1>;
        chosen {{ bootargs = "{' '.join(handoff.DT_ARGS)} {extra}"; }};
        memory@80000000 {{ device_type = "memory"; reg = <0 0x80000000 {bank}>; }};
    }};
    """
    return subprocess.check_output(["dtc", "-q", "-I", "dts", "-O", "dtb"], input=dts.encode())


class HandoffTests(unittest.TestCase):
    def test_ikconfig_drives_console_advisory(self):
        self.assertFalse(handoff.kernel_config(image()))
        self.assertTrue(handoff.kernel_config(image(change="CONFIG_BOOT_CONFIG=y\nCONFIG_NULL_TTY=y")))

    def test_missing_bootconfig_or_conflicting_options(self):
        for setting in ("CONFIG_BOOT_CONFIG=m", "CONFIG_BOOT_CONFIG=y\nCONFIG_INITRAMFS_FORCE=y",
                        "CONFIG_BOOT_CONFIG=y\nCONFIG_SCSI_UFSHCD=m"):
            with self.subTest(setting=setting), self.assertRaises(handoff.Incompatible):
                handoff.kernel_config(image(change=setting))

    def test_arm64_and_embedded_config_headers(self):
        for bad in (image(flags=11), image()[:-1], image()[:64], image().replace(b"ARM", b"X86")):
            with self.assertRaises(handoff.Incompatible):
                handoff.kernel_config(bad)

    def test_modern_lz4_and_truncated_legacy_blocks(self):
        for bad in (b"\x04\x22\x4d\x18", handoff.LEGACY, handoff.LEGACY + b"\x05\0\0\0abc"):
            with self.assertRaises(handoff.Incompatible):
                handoff.legacy(bad, "fixture")

    def test_wrong_vendor_pages_command_line_fragment_and_bootconfig(self):
        good = vendor(b"raw")
        static_config = bytearray(good)
        static_config[2124] = 4
        for bad in (good[:4096], good.replace(b"bootconfig", b"bootconfiX"),
                    good.replace(b"\0\x08\0\0", b"\0\x10\0\0", 1),
                    vendor(b"raw", kind=2), bytes(static_config)):
            with self.assertRaises(handoff.Incompatible):
                handoff.vendor(bad, sidecar=False)

    def test_swapped_or_extra_android_payload(self):
        with self.assertRaises(handoff.Incompatible):
            handoff.android(android(b"generic", init=True), init=False)
        with self.assertRaises(handoff.Incompatible):
            handoff.android(android(b"kernel", init=False) + b"extra", init=False)

    @unittest.skipUnless(shutil.which("dtc") and shutil.which("fdtget"), "requires dtc and fdtget")
    def test_conflicting_arguments_and_incorrect_bank(self):
        handoff.device_tree(tree())
        for bad in (tree("rdinit=/bad"), tree("noinitrd"), tree("mem=1G"), tree(bank="0x40000000")):
            with self.assertRaises(handoff.Incompatible):
                handoff.device_tree(bad)

    @unittest.skipUnless(all(shutil.which(tool) for tool in ("dtc", "fdtget", "lz4")), "requires dtc and lz4")
    def test_complete_handoff_and_mixed_ramdisks(self):
        def pack(data):
            return subprocess.check_output(["lz4", "-l", "-9", "-q", "-c"], input=data)

        fields = [0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0, 11, 0]
        raw = b"070701" + b"".join(f"{n:08x}".encode() for n in fields) + b"TRAILER!!!\0\0\0\0"
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            (root / "boot.img").write_bytes(android(pack(image()), init=False))
            (root / "vendor_kernel_boot.img").write_bytes(vendor(pack(b"opaque payload"), dtb=tree()))
            (root / "vendor_boot.img").write_bytes(vendor(pack(raw)))
            (root / "init_boot.img").write_bytes(android(pack(raw), init=True))
            self.assertFalse(handoff.audit(root))
            (root / "init_boot.img").write_bytes(android(raw, init=True))
            with self.assertRaisesRegex(handoff.Incompatible, "init_boot requires legacy LZ4"):
                handoff.audit(root)


if __name__ == "__main__":
    unittest.main()
