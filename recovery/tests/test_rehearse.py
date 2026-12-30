# SPDX-License-Identifier: GPL-2.0-only
"""Small local fixtures only. No stock files, USB tools or running VM."""
from contextlib import redirect_stderr, redirect_stdout
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

with patch.object(sys, "path", [str(Path(__file__).resolve().parents[1]), *sys.path]):
    import rehearse as app


def sha(data):
    return hashlib.sha256(data).hexdigest()


class Rehearse(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(tmp).resolve()
        previous = os.umask(0o077)
        self.addCleanup(os.umask, previous)
        for name in ("owner", "boot", "unsigned", "staged"):
            (self.root / name).mkdir()
        self.work = self.root / "staged"
        self.bundle_file = self.root / "SHA256SUMS"
        self.manifest = self.root / "owner/MANIFEST.json"
        self.inventory = b""
        for name in sorted(app.INPUTS):
            data = name.encode()
            (self.root / name).write_bytes(data)
            self.inventory += f"{sha(data)}  {name}\n".encode()
        self.bundle_file.write_bytes(self.inventory)
        self.images = {}
        capacities = {}
        for part in app.PARTS:
            name = part + ".img"
            data = name.encode() * 4
            capacities[f"partition-size:{part}_b"] = len(data)
            self.images[name] = {"sha256": sha(data), "size": len(data),
                                 "avb_footer": part in ("boot", "init_boot")}
            (self.root / "owner" / name).write_bytes(data)
            (self.work / (part + "_b")).write_bytes(data)
        self.enterContext(patch.object(app.slots, "SIZES", capacities))
        self.profile = {**app.PROFILE, "images": self.images, "security_patch": "2026-12-05"}
        self.manifest.write_text(json.dumps(self.profile))
        self.factory = self.root / "factory"
        self.ota = self.root / "ota"
        self.factory.write_bytes(b"stock")
        self.ota.write_bytes(b"ota")
        self.enterContext(patch.object(app.stock, "FACTORY_SIZE", 5))
        self.enterContext(patch.object(app.stock, "OTA_SIZE", 3))
        self.vm = self.enterContext(patch.object(app.handoff, "run"))
        self.archive = self.enterContext(patch.object(app.stock, "check_archive", side_effect=self.report))
        self.banner = io.StringIO()
        self.enterContext(redirect_stdout(self.banner))
        self.enterContext(redirect_stderr(self.banner))

    def report(self, path):
        if path == self.factory:
            return dict(kind="factory", size=5, sha256=app.stock.FACTORY_SHA256)
        self.assertEqual(path, self.ota)
        return dict(kind="full OTA", size=3, sha256=app.stock.OTA_SHA256)

    def argv(self):
        return [str(self.root), "--manifest-sha256", sha(self.manifest.read_bytes()),
                "--bundle-sha256", sha(self.bundle_file.read_bytes()),
                "--factory", str(self.factory), "--ota", str(self.ota), "--tools", str(self.root)]

    def test_whole_run_exercises_faults_only_on_disposable_copies(self):
        before = {p.name: p.read_bytes() for p in self.manifest.parent.iterdir()}
        with patch.object(app, "check_copies", wraps=app.check_copies) as check:
            self.assertEqual(app.main(self.argv()), 0)
        self.assertEqual(check.call_count, 1 + 3 * 5)
        self.assertEqual(self.archive.call_count, 2)
        self.vm.assert_called_once()
        self.assertFalse(self.vm.call_args.args[1].exists())
        self.assertFalse(check.call_args.args[0].exists())
        self.assertEqual(before, {p.name: p.read_bytes() for p in self.manifest.parent.iterdir()})
        self.assertEqual(self.banner.getvalue().count("Short and changed copies rejected"), 5)

    def test_fault_check_must_itself_fail_closed(self):
        with patch.object(app, "check_copies") as check:
            self.assertEqual(app.main(self.argv()), 1)
        self.assertFalse(check.call_args.args[0].exists())
        self.assertNotIn("rehearsal passed", self.banner.getvalue())

    def test_inventory_and_index_require_independent_pins(self):
        for path in self.bundle_file, self.manifest:
            args = self.argv()
            data = path.read_bytes()
            path.write_bytes(data + b"\n")
            self.assertEqual(app.main(args), 1)
            path.write_bytes(data)
        self.archive.assert_not_called()

    def test_wrong_profile_and_numeric_false_fail_before_assembly(self):
        for field, value in (("slot", "a"), ("device", "other"), ("stock_vbmeta_matches", 0),
                             ("security_patch", "2021-01-01"), ("factory_sha256", "0" * 64)):
            self.manifest.write_text(json.dumps({**self.profile, field: value}))
            self.assertEqual(app.main(self.argv()), 1)
        self.archive.assert_not_called()

    def test_invalid_capacity_footer_and_file_set(self):
        record = self.images["boot.img"]
        for key, value in (("size", True), ("size", record["size"] + 1), ("size", 1),
                           ("avb_footer", False), ("sha256", "x" * 64)):
            with patch.dict(record, {key: value}):
                self.manifest.write_text(json.dumps(self.profile))
                self.assertEqual(app.main(self.argv()), 1)
        self.images["../boot_a"] = record
        self.manifest.write_text(json.dumps(self.profile))
        self.assertEqual(app.main(self.argv()), 1)
        self.archive.assert_not_called()

    def test_changed_kernel_duplicate_and_unknown_paths(self):
        one = self.inventory.splitlines()[0]
        for line in (one, b"0" * 64 + b"  ../other"):
            self.bundle_file.write_bytes(self.inventory + line + b"\n")
            self.assertEqual(app.main(self.argv()), 1)
        self.bundle_file.write_bytes(self.inventory)
        (self.root / "boot/Image").write_bytes(b"changed")
        self.assertEqual(app.main(self.argv()), 1)
        self.archive.assert_not_called()

    def test_missing_extra_short_and_equal_length_corruption(self):
        app.check_copies(self.work, self.images)
        for part in app.PARTS:
            path = self.work / (part + "_b")
            data = path.read_bytes()
            path.unlink()
            with self.assertRaises(ValueError):
                app.check_copies(self.work, self.images)
            for attempt in (data[:-1], b"\0" * len(data)):
                path.write_bytes(attempt)
                with self.assertRaises(ValueError):
                    app.check_copies(self.work, self.images)
            path.write_bytes(data)
        (self.work / "boot_a").touch()
        with self.assertRaises(ValueError):
            app.check_copies(self.work, self.images)

    def test_links_and_overwrites_refused(self):
        name = "boot.img"
        src = self.root / "owner" / name
        dest = self.work / "boot_b"
        with self.assertRaises(FileExistsError):
            app.copy_image(src, dest, self.images[name])
        dest.unlink()
        for link in (dest.symlink_to, dest.hardlink_to):
            link(src)
            with self.assertRaises(ValueError):
                app.check_copies(self.work, self.images)
            dest.unlink()

    def test_bad_archive_prevents_handoff(self):
        self.archive.side_effect = [self.report(self.factory), self.report(self.factory)]
        self.assertEqual(app.main(self.argv()), 1)
        self.vm.assert_not_called()

    def test_changed_index_during_handoff_never_staged(self):
        self.vm.side_effect = lambda *_: self.manifest.write_bytes(b"{}")
        with patch.object(app, "exercise") as exercise:
            self.assertEqual(app.main(self.argv()), 1)
        exercise.assert_not_called()

    def test_exception_does_not_emit_paths_or_archive_details(self):
        self.vm.side_effect = ValueError("private fixture")
        self.assertEqual(app.main(self.argv()), 1)
        self.assertNotIn("private fixture", self.banner.getvalue())
        self.assertNotIn(str(self.root), self.banner.getvalue())
