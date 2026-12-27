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
