# SPDX-License-Identifier: GPL-2.0-only
"""Synthetic tests. The optional AVB round trip uses local pinned tools only."""
import hashlib
import os
from pathlib import Path
import shutil
import struct
import tempfile
import unittest

from boot.owner import prepare as p


HEADER = """Algorithm:                SHA256_RSA4096
Rollback Index:           1796428800
Flags:                    0
Rollback Index Location:  0
Descriptors:
"""


class OwnerTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(os.umask, os.umask(0o077))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name).resolve()

    def test_cp4a_headers(self):
        for name in ("boot", "init_boot"):
            kernel, ramdisk, version = (100, 0, 0) if name == "boot" else (0, 44, 0x220001ac)
            header = bytearray(4096)
            struct.pack_into("<8s4I16xI", header, 0, b"ANDROID!", kernel, ramdisk, version, 1584, 4)
            p.android_header(header, name)
            header[16] ^= 2
            with self.assertRaises(p.Rejected):
                p.android_header(header, name)

    def test_wrong_rollback_or_flags(self):
        p.avb_header(HEADER)
        for old, new in (("1796428800", "1791158400"), ("1796428800", "1796428801"),
                         ("Flags:                    0", "Flags: 1"),
                         ("Location:  0", "Location:  2"), ("SHA256_RSA4096", "NONE")):
            with self.subTest(new=new), self.assertRaises(p.Rejected):
                p.avb_header(HEADER.replace(old, new))

    def test_private_files_refuse_other_readers_links_and_aliases(self):
        path = self.work / "fixture"
        path.touch()
        p.private(path)
        path.chmod(0o644)
        with self.assertRaises(p.Rejected):
            p.private(path)
        path.chmod(0o600)
        alias = self.work / "alias"
        alias.symlink_to(path)
        with self.assertRaises(p.Rejected):
            p.private(alias)
        os.link(path, self.work / "hardlink")
        with self.assertRaises(p.Rejected):
            p.private(path)

    def test_never_replace_existing_directory_or_dangling_symlink(self):
        source = self.work / "unsigned"
        source.mkdir()
        out = self.work / "owner"
        out.mkdir()
        with self.assertRaisesRegex(p.Rejected, "already exists"):
            p.prepare(source, self.work, self.work, create=True)
        out.rmdir()
        out.symlink_to(self.work / "missing")
        with self.assertRaisesRegex(p.Rejected, "already exists"):
            p.prepare(source, self.work, self.work, create=True)
        self.assertTrue(out.is_symlink())

    def test_tool_pin_checked_before_execution(self):
        source = self.work / "unsigned"
        source.mkdir()
        fake = self.work / next(iter(p.TOOLS))
        fake.parent.mkdir(parents=True)
        fake.write_text("raise Exception('untrusted')")
        with self.assertRaisesRegex(p.Rejected, "tool checksum"):
            p.prepare(source, self.work, self.work, create=True)
        self.assertFalse((self.work / "owner").exists())

    @unittest.skipUnless(os.environ.get("AKITA_AVB_TOOLS"), "optional local pinned AVB tool")
    def test_disposable_aosp_round_trip_and_corruption(self):
        src, dst = self.work / "unsigned", self.work / "owner"
        src.mkdir()
        for name, checksum in p.TOOLS.items():
            script = self.work / Path(name).name
            shutil.copyfile(Path(os.environ["AKITA_AVB_TOOLS"]) / name, script)
            self.assertEqual(p.digest(script), checksum)
        # Exercise the signing stage only. No factory image or actual initramfs.
        unsigned = {"images": {}}
        root = HEADER
        for name in p.SIZES:
            data = name.encode().ljust(4096, b"\0")
            path = src / (name + ".img")
            path.write_bytes(data)
            unsigned["images"][path.name] = {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
            if name in p.CHAIN:
                root += f"    Chain Partition descriptor:\n      Partition Name: {name}\n      Public key (sha1): fixture\n"
            else:
                root += f"    Hash descriptor:\n      Partition Name: {name}\n      Image Size: 8192 bytes\n"
        p.sign(self.work, src, dst)
        for create in (True, False):
            p.check_candidate(self.work, src, dst, unsigned, root, create=create)
        self.assertFalse((dst / "vbmeta.img").exists())
        for name in p.SIZES.keys() - p.CHAIN.keys():
            self.assertEqual((dst / (name + ".img")).read_bytes(), (src / (name + ".img")).read_bytes())
        with (dst / "MANIFEST.json").open("ab") as file:
            file.write(b" ")
        with self.assertRaisesRegex(p.Rejected, "openssl failed"):
            p.check_candidate(self.work, src, dst, unsigned, root, create=False)
        with (dst / "boot.img").open("r+b") as image:
            image.seek(8)
            image.write(b"X")
        with self.assertRaisesRegex(p.Rejected, "verify_image failed"):
            p.avb(self.work, "verify_image", "--image", dst / "boot.img", "--key", dst / "keys/public.pem")


if __name__ == "__main__":
    unittest.main()
