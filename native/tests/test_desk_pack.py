# SPDX-License-Identifier: GPL-2.0-only
"""Export inert fixtures to an in-memory tar without privileges or a guest."""

import hashlib
import io
import os
from pathlib import Path
import stat
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from compact.desk import pack  # noqa: E402


class Selection(unittest.TestCase):
    def test_application_boundaries(self):
        for name in ("usr/bin/epiphany", "usr/local/lib/akita/dialer/app.py", "usr/lib/libfixture.so.1",
                     "usr/lib/dri/virtio_gpu_dri.so", "usr/lib/python3.11/site-packages/gi/__init__.py",
                     "usr/lib/systemd/user/gvfs-daemon.service", "usr/share/applications/gnome-wifi-panel.desktop",
                     "usr/share/dbus-1/services/org.gnome.Calculator.service", "usr/share/icons/Test Folder/icon.svg",
                     "usr/share/fonts/noto/NotoSansKhmer-Regular.ttf"):
            self.assertTrue(pack.selected(name), name)
        for name in ("usr/bin/sh", "usr/bin/epiphany/extra", "usr/local/lib/akita/iroh/app.py",
                     "usr/lib/libasan.so.8", "usr/lib/dri/other.so", "usr/lib/python3.11/site-packages/pip/main.py",
                     "usr/lib/systemd/system/gvfs-daemon.service", "usr/share/applications/other.desktop",
                     "usr/share/dbus-1/system-services/org.gnome.Calculator.service", "usr/share/fonts/other.ttf",
                     "home/handset/Documents/a", "/usr/bin/epiphany"):
            self.assertFalse(pack.selected(name), name)
        for leaf in (".hidden", "../x", "a//x", "a\nb", "a.key", "a.pem", "x.pyc", "__pycache__/x", "a.la", "a.a",
                     " leading", "trailing ", "bad /nested", "a -> b"):
            self.assertFalse(pack.selected("usr/share/icons/" + leaf), leaf)

    def test_links_are_relative_and_stay_in_selection(self):
        name = "usr/bin/gnome-maps"
        target = "../share/gnome-maps/org.gnome.Maps"
        for path in (target, "./" + target, "/usr/share/gnome-maps/org.gnome.Maps"):
            self.assertEqual(pack.link(name, path), target)
        for path in ("", "epiphany\n", "sh", "/etc/passwd", "../../home/handset/a", "../../../usr/bin/epiphany",
                     "gnome-maps", "/usr/bin/gnome-maps", "../bin/./gnome-maps"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                pack.link(name, path)


class Export(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve() / "root"
        self.keep = (pack.LOCAL | pack.SIP | {"usr/share/applications/" + name for name in pack.LAUNCHERS}
                     | {"usr/bin/baresip", "usr/bin/nautilus", "usr/lib/libfixture.so.1"})
        self.marker = f"usr/lib/modules/{pack.BASE['RELEASE']}/modules.dep"
        self.owners = {}
        for name in self.keep | {self.marker, "etc/systemd/system/akita-access.service",
                                  "usr/lib/dconf-service", "usr/bin/sshd", "home/handset/Music/other.flac"}:
            self.write(name)
        (self.root / "usr/lib/libfixture.so").symlink_to("./libfixture.so.1")
        self.keep.add("usr/lib/libfixture.so")
        for folder, _, _ in os.walk(self.root):
            Path(folder).chmod(0o755)

    def write(self, name, uid=0):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"fixture")
        path.chmod(0o700 if "/bin/" in name else 0o600)
        self.owners[path.stat().st_ino] = uid
        return path

    def export(self, samples=False):
        # Model only UID. Keep actual inode, size, mode and descriptor checks.
        def owned(info):
            fields = list(info)
            fields[stat.ST_UID] = self.owners.get(info.st_ino, 0)
            return os.stat_result(fields)

        stream = io.BytesIO()
        lstat, fstat = Path.lstat, os.fstat
        with patch.object(Path, "lstat", lambda path: owned(lstat(path))), \
                patch.object(os, "fstat", lambda fd: owned(fstat(fd))):
            count = pack.pack(self.root, stream, samples=samples)
        self.assertEqual(count, len(self.keep))
        stream.seek(0)
        return tarfile.open(fileobj=stream, mode="r:")

    def test_export_omits_base_and_home_and_normalizes_metadata(self):
        self.assertTrue(pack.selected("usr/lib/dconf-service"))
        with self.export() as tar:
            self.assertEqual(tar.getnames(), sorted(self.keep) + ["format"])
            self.assertEqual(tar.extractfile("format").read(), b"akita-apps-1\n")
            self.assertEqual(tar.extractfile("usr/bin/nautilus").read(), b"fixture")
            self.assertEqual(tar.getmember("usr/bin/nautilus").mode, 0o755)
            self.assertEqual(tar.getmember("usr/lib/libfixture.so.1").mode, 0o644)
            alias = tar.getmember("usr/lib/libfixture.so")
            self.assertTrue(alias.issym())
            self.assertEqual(alias.linkname, "libfixture.so.1")

    def test_samples_need_opt_in_matching_digest_and_handset_ownership(self):
        paths = [self.write("home/handset/" + name, 1000) for name in pack.SAMPLES]
        with self.assertRaisesRegex(ValueError, "Unrecognized sample"):
            self.export(samples=True)
        with patch.dict(pack.SAMPLES, dict.fromkeys(pack.SAMPLES, hashlib.sha256(b"fixture").hexdigest())):
            with self.export(samples=True) as tar:
                samples = ["samples/" + name for name in pack.SAMPLES]
                self.assertEqual(tar.getnames(), sorted(self.keep) + samples + ["format"])
            self.owners[paths[0].stat().st_ino] = 0
            with self.assertRaisesRegex(ValueError, "owner"):
                self.export(samples=True)
            paths[0].unlink()
            paths[0].symlink_to(paths[1])
            with self.assertRaisesRegex(ValueError, "Linked sample"):
                self.export(samples=True)

    def test_stage_must_be_real_complete_and_match_release(self):
        alias = self.root.parent / "alias" / "root"
        alias.parent.mkdir()
        alias.symlink_to(self.root, target_is_directory=True)
        for root in (alias, Path("root")):
            with self.assertRaisesRegex(ValueError, "absolute"):
                pack.files(root)
        (self.root / "usr/share/applications/org.gnome.Maps.desktop").unlink()
        with self.assertRaisesRegex(ValueError, "Missing desktop"):
            self.export()
        (self.root / self.marker).unlink()
        with self.assertRaisesRegex(ValueError, "matching clean"):
            self.export()

    def test_refuse_wrong_owner_writable_files_and_directories(self):
        path = self.root / "usr/bin/nautilus"
        self.owners[path.stat().st_ino] = 1000
        with self.assertRaisesRegex(ValueError, "owner"):
            self.export()
        self.owners[path.stat().st_ino] = 0
        path.chmod(0o664)
        with self.assertRaisesRegex(ValueError, "immutable"):
            self.export()
        path.parent.chmod(0o775)
        with self.assertRaisesRegex(ValueError, "Unsafe stage directory"):
            self.export()


if __name__ == "__main__":
    unittest.main()
