#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Host-side checks for the akita Android-v4 image packager.

Run with ``python3 -m unittest discover -s boot/tests``. Fixtures are made in
temporary directories. The tests do not require a phone, factory images, or
private project inputs.
"""

from __future__ import annotations

import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

BOOT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BOOT_DIR))
import build  # noqa: E402


def cpio_record(name: str, mode: int, data: bytes = b"") -> bytes:
    encoded_name = name.encode() + b"\0"
    fields = [0, mode, 0, 0, 1, 0, len(data), 0, 0, 0, 0, len(encoded_name), 0]
    result = b"070701" + b"".join(f"{value:08x}".encode() for value in fields) + encoded_name
    result += b"\0" * (-len(result) % 4)
    result += data
    return result + b"\0" * (-len(result) % 4)


def make_cpio(path: Path, entries: list[tuple[str, int, bytes]]) -> None:
    raw = b"".join(cpio_record(name, mode, data) for name, mode, data in entries)
    raw += cpio_record("TRAILER!!!", 0)
    source = path.with_suffix(".cpio")
    source.write_bytes(raw)
    subprocess.run(["lz4", "-l", "-q", "-f", str(source), str(path)], check=True)
    source.unlink()


def selector_dts(root_compatible: str = '"google,zuma-akita", "google,zuma"') -> str:
    return f'''/dts-v1/;
/ {{
    compatible = {root_compatible};
    soc_compatible {{
        B0_IPOP {{ product_id = <0x9865>; major = <1>; minor = <0>; pkg_mode = <1>; }};
        B1_IPOP {{ product_id = <0x9865>; major = <1>; minor = <1>; pkg_mode = <1>; }};
    }};
}};
'''


@unittest.skipUnless(shutil.which("lz4"), "lz4 is required")
class InitramfsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="akita-cpio-test-")
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def test_placeholder_is_a_legacy_lz4_frame_with_only_the_newc_trailer(self):
        path = self.root / "empty.lz4"
        build.write_empty_ramdisk(path, "lz4")
        self.assertEqual(path.read_bytes()[:4], bytes.fromhex("02214c18"))
        self.assertEqual(subprocess.check_output(["lz4", "-dc", str(path)]), build.newc_empty())
        with self.assertRaises(FileExistsError):
            build.write_empty_ramdisk(path, "lz4")

    def test_raw_newc_and_modern_lz4_initramfs_are_rejected(self):
        raw = cpio_record("init", stat.S_IFREG | 0o755, b"executable") + cpio_record("TRAILER!!!", 0)
        for data in [raw, subprocess.check_output(["lz4", "-q", "-c"], input=raw)]:
            path = self.root / "rejected.lz4"
            path.write_bytes(data)
            with self.assertRaisesRegex(ValueError, "legacy LZ4"):
                build.check_cpio_newc(path, "lz4")

    def test_executable_init_file_is_accepted(self):
        archive = self.root / "init.cpio.lz4"
        make_cpio(archive, [("./init", stat.S_IFREG | 0o755, b"test-init")])
        build.check_cpio_newc(archive, "lz4")

    def test_in_root_init_symlink_is_accepted(self):
        archive = self.root / "init.cpio.lz4"
        make_cpio(archive, [("./init", stat.S_IFLNK | 0o777, b"bin/init-real"),
                            ("./bin/init-real", stat.S_IFREG | 0o755, b"test-init")])
        build.check_cpio_newc(archive, "lz4")

    def test_sbin_only_nonexecutable_empty_and_escaping_init_are_rejected(self):
        cases = [
            [("./sbin/init", stat.S_IFREG | 0o755, b"test-init")],
            [("./init", stat.S_IFREG | 0o644, b"test-init")],
            [("./init", stat.S_IFREG | 0o755, b"")],
            [("./init", stat.S_IFLNK | 0o777, b"../../outside")],
        ]
        for index, entries in enumerate(cases):
            with self.subTest(index=index):
                archive = self.root / f"bad-{index}.cpio.lz4"
                make_cpio(archive, entries)
                with self.assertRaises(ValueError):
                    build.check_cpio_newc(archive, "lz4")


@unittest.skipUnless(shutil.which("dtc"), "dtc is required")
class DeviceTreeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="akita-dtb-test-")
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def compile(self, name: str, source: str) -> Path:
        dts = self.root / f"{name}.dts"
        dtb = self.root / f"{name}.dtb"
        dts.write_text(source, encoding="utf-8")
        subprocess.run(["dtc", "-q", "-I", "dts", "-O", "dtb", "-o", str(dtb), str(dts)], check=True)
        return dtb

    def test_exact_akita_compatible_and_selectors_are_accepted(self):
        dtb = self.compile("good", selector_dts())
        build.check_akita_selector(dtb, "dtc", self.root)

    def test_wrong_board_compatible_is_rejected(self):
        dtb = self.compile("bad", selector_dts('"google,zuma-other", "google,zuma"'))
        with self.assertRaises(ValueError):
            build.check_akita_selector(dtb, "dtc", self.root)

    def test_overlay_mutation_is_rejected(self):
        unsafe = '/dts-v1/; /plugin/; / { fragment@0 { target-path="/"; __overlay__ { status="okay"; }; }; };'
        with self.assertRaises(ValueError):
            build.check_safe_overlay_source(unsafe, "test overlay")


@unittest.skipUnless(shutil.which("lz4"), "lz4 is required")
class KernelTests(unittest.TestCase):
    def test_raw_and_lz4_arm64_image_headers_are_accepted(self):
        with tempfile.TemporaryDirectory(prefix="akita-kernel-test-") as directory:
            root = Path(directory)
            image = bytearray(64)
            image[0x38:0x3c] = b"ARM\x64"
            raw = root / "Image"
            raw.write_bytes(image)
            compressed = root / "Image.lz4"
            subprocess.run(["lz4", "-q", "-f", str(raw), str(compressed)], check=True)
            build.check_kernel(raw, "lz4")
            build.check_kernel(compressed, "lz4")


if __name__ == "__main__":
    unittest.main(verbosity=2)
