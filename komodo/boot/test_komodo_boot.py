# SPDX-License-Identifier: GPL-2.0-only
"""Host-only tests. No phone, downloaded tools, real images or keys required."""

from contextlib import redirect_stdout
from dataclasses import replace
import hashlib
import io
import json
import subprocess
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import catalog
import lab
from layout import LEGACY, ORIGINAL, STAGE1, Payload


DEC = "CP4A.261205.008.B2"
NOV = "CP4A.261105.040.A1"
# Pinned AOSP mkbootimg.py + mkdtboimg.py applied to the synthetic inputs below.
# Reproduce with lab.write_images using the scripts in boot/toolchain.lock.json.
FIXTURE_SHA256 = {
    "boot.img": "0cc4deed7e9b7178531a58eb3d9e78499874e43934ac2f18bb56c55e1e86a1dc",
    "init_boot.img": "edc6f94798a79ee3ab6ad8336d4e8cf3327a558acbbd166b860be5aac7ad3523",
    "vendor_boot.img": "0ac90a03d2719b1b913296b33be3fafef69198e8c3dea203cf70b24780b626ad",
    "vendor_kernel_boot.img": "2047c4ba4b75b43e50d568930282fff040ef0610f14ae4e908b7f0910264f419",
    "dtbo.img": "824520feb16349438a85b683130f7ef934d2872d4f53d971f7fdc1165a036521",
}


class LabTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name)
        # Section markers only. These inputs cannot pass a board or kernel check.
        self.payload = Payload(LEGACY + b"\1" * 4110, LEGACY + b"\2" * 19,
                               LEGACY + b"\3" * 2051, b"dtb" * 17, b"selector" * 24)
        for name, data in self.payload.expected("2026-12"):
            path = self.out / name
            path.write_bytes(data)
            path.chmod(0o600)
        lab.audit(self.out, DEC, self.payload, {}, creating=True)
        self.manifest = self.out / lab.MANIFEST
        self.manifest.chmod(0o600)

    def check(self):
        lab.audit(self.out, DEC, self.payload, {})

    def test_aosp_layout(self):
        self.check()
        self.assertEqual({name: lab.SHA256(self.out / name) for name in lab.LIMITS}, FIXTURE_SHA256)

    def test_stage1_cmdline_and_manifest(self):
        stage = replace(self.payload, release=STAGE1)
        expected = dict(stage.expected("2026-12"))
        digest = hashlib.sha256(expected["vendor_boot.img"]).hexdigest()
        # AOSP writer applied to this same fixture and exact stage 1 command line.
        self.assertEqual(digest, "511f8a62b37262a9c398639a4589fdbfa9a9f59f44230a80b8dfc63922ec53b9")
        with self.assertRaisesRegex(ValueError, "vendor_boot.img differs"):
            lab.audit(self.out, DEC, stage, {})
        self.manifest.unlink()
        vendor = self.out / "vendor_boot.img"
        vendor.write_bytes(expected[vendor.name])
        lab.audit(self.out, DEC, stage, {}, creating=True)
        self.manifest.chmod(0o600)
        lab.audit(self.out, DEC, stage, {})
        self.assertEqual(json.loads(self.manifest.read_bytes())["kernel_release"], STAGE1)
        with self.assertRaisesRegex(ValueError, "vendor_boot.img differs"):
            self.check()
        for command in (b"", b"gs_decon.stage=2", b"gs_decon.stage=1 gs_decon.stage=2",
                        b"gs_decon.stage=1\0gs_decon.stage=2"):
            data = bytearray(expected[vendor.name])
            data[28:2076] = command.ljust(2048, b"\0")
            vendor.write_bytes(data)
            with self.subTest(command=command), self.assertRaisesRegex(ValueError, "vendor_boot.img differs"):
                lab.audit(self.out, DEC, stage, {})

    def test_unknown_release_has_no_header(self):
        with self.assertRaisesRegex(ValueError, "unrecognized"):
            replace(self.payload, release=ORIGINAL + "-extra").check(self.out, "2026-12")

    def test_corrupt_headers_payloads_and_padding(self):
        for name, offset in (
            ("boot.img", 40), ("boot.img", 1580), ("boot.img", -1),
            ("init_boot.img", 16), ("vendor_boot.img", 12), ("vendor_boot.img", 28),
            ("vendor_kernel_boot.img", 2100), ("vendor_kernel_boot.img", 2116),
            ("vendor_kernel_boot.img", 4096), ("vendor_kernel_boot.img", 8192),
            ("vendor_kernel_boot.img", 10248), ("dtbo.img", 36), ("dtbo.img", 44),
            ("dtbo.img", 64),
        ):
            with self.subTest(name=name, offset=offset):
                path = self.out / name
                original = path.read_bytes()
                damaged = bytearray(original)
                damaged[offset] ^= 1
                path.write_bytes(damaged)
                with self.assertRaisesRegex(ValueError, "differs"):
                    lab.audit(self.out, DEC, self.payload, {}, creating=False)
                path.write_bytes(original)

    def test_reject_akita_selector_with_correct_revision(self):
        path = self.out / "dtbo.img"
        data = bytearray(path.read_bytes())
        data[40:44] = (0x40406).to_bytes(4, "big")
        path.write_bytes(data)
        report = json.loads(self.manifest.read_bytes())
        report["images"]["dtbo.img"]["sha256"] = lab.SHA256(path)
        self.manifest.write_text(json.dumps(report, sort_keys=True, indent=2) + "\n")
        with self.assertRaisesRegex(ValueError, "dtbo.img differs"):
            self.check()

    def test_reject_other_month_or_ramdisk(self):
        with self.assertRaisesRegex(ValueError, "init_boot.img differs"):
            lab.audit(self.out, NOV, self.payload, {})
        with self.assertRaisesRegex(ValueError, "legacy LZ4"):
            lab.audit(self.out, DEC, replace(self.payload, ramdisk_lz4=b"070701"), {})

    def test_reject_changed_manifest(self):
        self.manifest.write_bytes(self.manifest.read_bytes().replace(b'"installable": false', b'"installable": true'))
        with self.assertRaisesRegex(ValueError, "manifest mismatch"):
            self.check()

    def test_reject_extra_image(self):
        (self.out / "vbmeta.img").write_bytes(b"unexpected")
        with self.assertRaisesRegex(ValueError, "contents"):
            self.check()

    def test_reject_exposed_image(self):
        (self.out / "vendor_kernel_boot.img").chmod(0o644)
        with self.assertRaisesRegex(ValueError, "owner-private"):
            self.check()

    def test_reject_unpinned_tools(self):
        path = self.out / lab.TOOLS[0]
        path.parent.mkdir(parents=True)
        path.write_bytes(b"untrusted tool")
        with self.assertRaisesRegex(ValueError, "unverified AOSP"):
            lab.tools_in(self.out, self.out / "staging")


class ProfileTest(unittest.TestCase):
    def dispatch(self, board_release, checker_release):
        def report(data):
            return subprocess.CompletedProcess([], 0, json.dumps(data).encode())

        board = report({"status": "verified", "release": board_release})
        checked = report({"release": checker_release})
        with patch("lab.subprocess.run", side_effect=(board, checked)) as run, redirect_stdout(io.StringIO()):
            release = lab.checked_release(Path("board"), Path("dtb"), Path("selector"), Path("Image"))
        self.assertEqual(run.call_count, 2)
        self.assertEqual(release, board_release)
        return Path(run.call_args.args[0][2])

    def test_exact_dispatch(self):
        for release, checker in ((ORIGINAL, "kernel"), (STAGE1, "peripherals")):
            self.assertEqual(self.dispatch(release, release), lab.ROOT / "komodo" / checker / "check.py")

    def test_disagreement_fails_closed(self):
        for board, checker in ((STAGE1, ORIGINAL), (ORIGINAL, STAGE1), (STAGE1 + "-extra", STAGE1),
                               (None, ORIGINAL), ("", ORIGINAL)):
            with self.subTest(board=board), self.assertRaises(ValueError):
                self.dispatch(board, checker)


class CatalogTest(unittest.TestCase):
    def test_komodo_references(self):
        refs = catalog.REFERENCES
        self.assertEqual(len(refs), 10)
        self.assertEqual(len({digest for ref in refs.values() for digest in ref[1:]}), 20)
        self.assertEqual(refs[DEC].factory, "323a32e68014b47d6b88d0f4041f00822a14f7677eeaf9c652202ae67bd44053")
        self.assertEqual(refs[DEC].ota, "507eb8b8c66ff5a11840c0386d7a8678d2feaabaf531e1537936db1aedf2633e")
        self.assertNotEqual(refs["CP2A.260605.012"].ota, refs["CP2A.260605.012.C1"].ota)

    def test_exact_build_kind_bytes_and_file_type(self):
        data = b"synthetic archive"
        digest = hashlib.sha256(data).hexdigest()
        fixture = catalog.REFERENCES[DEC]._replace(ota=digest)
        with tempfile.TemporaryDirectory() as tmp, patch.dict(catalog.REFERENCES, {DEC: fixture}):
            path = Path(tmp) / "renamed.zip"
            path.write_bytes(data)
            self.assertEqual(catalog.verify(path, DEC, "ota"), digest)
            for build, kind in ((DEC, "factory"), (NOV, "ota"), (DEC[:-3], "ota"), (DEC, "other")):
                with self.assertRaises(ValueError):
                    catalog.verify(path, build, kind)
            link = path.with_suffix(".link")
            link.symlink_to(path)
            with self.assertRaises(ValueError):
                catalog.verify(link, DEC, "ota")
            path.write_bytes(data + b"!")
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                catalog.verify(path, DEC, "ota")


if __name__ == "__main__":
    unittest.main()
