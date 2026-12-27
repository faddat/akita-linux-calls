# SPDX-License-Identifier: GPL-2.0-only
"""Host-only tests. No phone, downloaded tools, real images or keys required."""

from argparse import Namespace
from dataclasses import replace
import hashlib
import json
import subprocess
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import catalog
import lab
from layout import LEGACY, RELEASE, Payload


DEC = "CP4A.261205.008.B2"
NOV = "CP4A.261105.040.A1"
# Pinned AOSP mkbootimg.py + mkdtboimg.py applied to the synthetic inputs below.
# Reproduce with lab.write_images using the scripts in boot/toolchain.lock.json.
FIXTURE_SHA256 = {
    "boot.img": "0cc4deed7e9b7178531a58eb3d9e78499874e43934ac2f18bb56c55e1e86a1dc",
    "init_boot.img": "edc6f94798a79ee3ab6ad8336d4e8cf3327a558acbbd166b860be5aac7ad3523",
    "vendor_boot.img": "d12a9c5aa58ece2837bbc7af6572cb20ea1e01e90b7fe55904c5c2caf46c8655",
    "vendor_kernel_boot.img": "2047c4ba4b75b43e50d568930282fff040ef0610f14ae4e908b7f0910264f419",
    "dtbo.img": "ceae04cfaafdfc692a1e5ba948d823eea0ff76ee8543ed434d6332cdf9fb8d5a",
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

    def test_manifest_scope(self):
        data = json.loads(self.manifest.read_bytes())
        self.assertEqual(data["device"], "husky")
        self.assertEqual(data["dtbo"], {"board_id": "0x40206", "board_rev": "0x10000"})
        self.assertEqual(data["kernel_release"], "7.3.0-rc6-husky-ram-03014b76")
        self.assertEqual(data["avb"], "absent")
        for field in ("hardware_tested", "installable", "temporary_boot_verified"):
            self.assertIs(data[field], False)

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

    def test_reject_cross_device_selector_even_with_matching_hash(self):
        path = self.out / "dtbo.img"
        data = bytearray(path.read_bytes())
        report = json.loads(self.manifest.read_bytes())
        # Matching MP revision on Shiba, Akita, Komodo. Also reject the stock index as board ID.
        for board_id in (0x40306, 0x40406, 0x60806, 8):
            data[40:44] = board_id.to_bytes(4, "big")
            path.write_bytes(data)
            report["dtbo"]["board_id"] = hex(board_id)
            report["images"]["dtbo.img"]["sha256"] = lab.SHA256(path)
            self.manifest.write_text(json.dumps(report, sort_keys=True, indent=2) + "\n")
            with self.subTest(board_id=board_id), self.assertRaisesRegex(ValueError, "dtbo.img differs"):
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

    def test_reject_replaced_links(self):
        image = self.out / "vendor_kernel_boot.img"
        with tempfile.TemporaryDirectory() as folder:
            duplicate = Path(folder) / "link"
            duplicate.hardlink_to(image)
            with self.assertRaisesRegex(ValueError, "hard links"):
                self.check()
            image.unlink()
            image.symlink_to(duplicate)
            with self.assertRaisesRegex(ValueError, "regular file"):
                self.check()

    def test_refuse_unsafe_or_existing_output_before_input_checks(self):
        args = Namespace(mode="build", board=self.out / "board", selector=Path("test"))
        args.board.mkdir()
        with patch("lab.inputs") as read:
            for target in (lab.ROOT / "test.img", args.board / "images", self.manifest):
                args.out = target
                with self.subTest(target=target), self.assertRaises(ValueError):
                    lab.execute(args)
            read.assert_not_called()


class ProfileTest(unittest.TestCase):
    def dispatch(self, board_release, checker_release, status="verified", **overrides):
        def report(data):
            return subprocess.CompletedProcess([], 0, json.dumps(data).encode())

        board = report({"status": status, "release": board_release})
        hashes = {"zuma-husky.dtb": "a" * 64, "Image": "b" * 64, "selector.dtbo": "c" * 64}
        kernel = report({"release": checker_release, "dtb_sha256": hashes["zuma-husky.dtb"],
                         "image_sha256": hashes["Image"], "selector_sha256": hashes["selector.dtbo"],
                         **overrides})
        with patch("lab.subprocess.run", side_effect=(board, kernel)) as run:
            lab.verify_inputs(Path("board"), Path("selector"), hashes)
        commands = [call.args[0][2:] for call in run.call_args_list]
        self.assertEqual(commands, [
            [str(lab.ROOT / "native/board_check.py"), "--device", "husky", Path("board")],
            [str(lab.ROOT / "husky/kernel/check.py"), "--dtb", Path("board/zuma-husky.dtb"),
             "--selector", Path("selector"), "--image", Path("board/Image")],
        ])

    def test_husky_only(self):
        self.dispatch(RELEASE, RELEASE)
        for other in (None, "", RELEASE + "-extra", RELEASE.replace("husky", "komodo")):
            for board, kernel in ((RELEASE, other), (other, RELEASE), (other, other)):
                with self.subTest(board=board, kernel=kernel), self.assertRaises(ValueError):
                    self.dispatch(board, kernel)
        with self.assertRaisesRegex(ValueError, "unverified"):
            self.dispatch(RELEASE, RELEASE, "rejected")

    def test_stale_report(self):
        for field in ("dtb_sha256", "selector_sha256", "image_sha256"):
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "hash mismatch"):
                self.dispatch(RELEASE, RELEASE, **{field: "f" * 64})

    def test_changed_input(self):
        with tempfile.TemporaryDirectory() as tmp:
            board = Path(tmp)
            for name in ("Image", "zuma-husky.dtb", "initramfs.cpio.lz4", "selector.dtbo"):
                (board / name).write_bytes(b"original")

            def change_input(board, selector, digests):
                (board / "initramfs.cpio.lz4").write_bytes(b"replacement")

            with patch("lab.verify_inputs", side_effect=change_input), self.assertRaisesRegex(
                    ValueError, "inputs changed"):
                lab.inputs(board, board / "selector.dtbo")


class CatalogTest(unittest.TestCase):
    def test_husky_references(self):
        refs = catalog.REFERENCES
        self.assertEqual([ref.month for ref in refs.values()], [f"2026-{m:02}" for m in range(6, 13)])
        self.assertEqual(len({digest for ref in refs.values() for digest in ref[1:]}), 14)
        # Independently reviewed mapping of Husky build, month, factory and full OTA.
        encoded = json.dumps(refs, sort_keys=True).encode()
        self.assertEqual(hashlib.sha256(encoded).hexdigest(),
                         "5a098c5c44d11e2ad08926660ba670373853e8ca30348854058b5ec44b9b94bf")
        self.assertNotIn("CP2A.260605.012.C1", refs)  # A Komodo suffix

    def test_exact_build_kind_bytes_and_file_type(self):
        data = b"synthetic archive" * 66000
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
