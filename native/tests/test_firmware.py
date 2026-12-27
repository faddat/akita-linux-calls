# SPDX-License-Identifier: GPL-2.0-only
import hashlib
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import firmware


class Staging(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.root = self.base / "root"
        unit = self.root / "etc/systemd/system/akita-access.service"
        unit.parent.mkdir(parents=True)
        unit.touch()
        self.wifi, self.bt = self.base / "wifi", self.base / "bt"
        for tree, items in ((self.wifi, firmware.WIFI), (self.bt, firmware.BT)):
            (tree / "brcm").mkdir(parents=True)
            lines = []
            for name in items:
                dummy = name.encode()
                (tree / name).write_bytes(dummy)
                lines.append(f"{hashlib.sha256(dummy).hexdigest()}  {name}\n")
            (tree / "MANIFEST.sha256").write_text("".join(lines))
            (tree / "brcm/unlisted").touch()
        self.target = self.root / "usr/lib/firmware/updates"

    def test_closed_selection(self):
        firmware.stage(self.root, self.wifi, self.bt)
        files = [str(p.relative_to(self.target)) for p in self.target.rglob("*") if p.is_file()]
        self.assertCountEqual(files, firmware.WIFI + firmware.BT)
        with self.assertRaises(ValueError):
            firmware.stage(self.root, self.wifi)

    def test_unlisted_manifest_path(self):
        with (self.wifi / "MANIFEST.sha256").open("a") as entries:
            entries.write("a"*64 + "  brcm/../../other\n")
        with self.assertRaises(ValueError):
            firmware.stage(self.root, self.wifi)
        self.assertFalse(self.target.exists())

    def test_bad_second_manifest_is_atomic(self):
        (self.bt / firmware.BT[0]).write_bytes(b"corrupt")
        with self.assertRaises(ValueError):
            firmware.stage(self.root, self.wifi, self.bt)
        self.assertFalse(self.target.exists())

    def test_linked_input_rejected(self):
        file = self.wifi / firmware.WIFI[1]
        file.rename(self.base / "file")
        file.symlink_to(self.base / "file")
        with self.assertRaises(ValueError):
            firmware.stage(self.root, self.wifi)

    def test_rejects_destination_redirect(self):
        (self.root / "usr").symlink_to(self.base)
        with self.assertRaises(ValueError):
            firmware.stage(self.root, self.wifi)

    def test_root_refused(self):
        with self.assertRaises(ValueError):
            firmware.stage(Path("/"), self.wifi)

    def make_regdb(self):
        parent = self.base / "regdb"
        parent.mkdir()
        pairs = {"regulatory.db": b"test", "regulatory.db.p7s": b"signature"}
        hashes = {n: hashlib.sha256(b).hexdigest() for n, b in pairs.items()}
        for n, b in pairs.items():
            (parent / n).write_bytes(b)
        (parent / "MANIFEST.sha256").write_text("".join(f"{h}  {n}\n" for n, h in hashes.items()))
        return parent, hashes

    def test_regdb_untrusted_manifest(self):
        parent, _ = self.make_regdb()
        with self.assertRaisesRegex(ValueError, "Unrecognized regulatory"):
            firmware.stage(self.root, self.wifi, self.bt, parent)
        self.assertFalse(self.target.exists())

    def test_regdb_pinned_pair(self):
        from unittest.mock import patch
        parent, hashes = self.make_regdb()
        with patch.object(firmware.runpy, "run_path", return_value={"SHA256": hashes}):
            firmware.stage(self.root, self.wifi, self.bt, parent)
        for n, h in hashes.items():
            self.assertEqual(hashlib.sha256((self.target / n).read_bytes()).hexdigest(), h)
            self.assertEqual((self.target / n).stat().st_mode & 0o777, 0o644)
        self.assertFalse((self.target / "MANIFEST.sha256").exists())

    def test_regdb_linked_dir_refused(self):
        parent, _ = self.make_regdb()
        link = self.base / "link"
        link.symlink_to(parent)
        with self.assertRaises(ValueError):
            firmware.stage(self.root, self.wifi, self.bt, link)
        self.assertFalse(self.target.exists())
