# SPDX-License-Identifier: GPL-2.0-only
"""Only disposable synthetic home directories. No GTK or real user data."""

import os
from pathlib import Path
import runpy
import stat
import tempfile
import unittest
from unittest.mock import patch

APPS = Path(__file__).resolve().parents[1] / "compact/apps"
ST = runpy.run_path(str(APPS / "storage.py"))
Storage = ST["Storage"]
Note = runpy.run_path(str(APPS / "notes.py"))["Note"]
FILES = runpy.run_path(str(APPS / "files.py"))


class StorageTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.docs = Storage("Documents", home=self.home)
        self.path = self.home / "Documents"

    def test_session_file_is_readable_and_respects_limits(self):
        note = "ជំរាបសួរ.txt"
        self.docs.save(note, b"")
        self.assertEqual(self.docs.read(note, 0), b"")
        self.docs.save(note, b"rain", previous=b"")
        self.assertEqual(self.docs.size(note), 4)
        self.assertEqual(self.docs.read(note, 4), b"rain")
        self.assertEqual(self.docs.names(), [note])
        with self.assertRaises(ValueError):
            self.docs.read(note, 3)
        for p, mode in ((self.path, 0o700), (self.path / note, 0o600)):
            self.assertEqual(stat.S_IMODE(p.stat().st_mode), mode)
        self.docs.delete(note, b"rain")
        self.assertEqual(self.docs.names(), [])

    def test_reject_unsafe_paths_and_aliases(self):
        for name in ("", "..", ".draft", "/test", "a/b", "a\\b", "a\0b", "a\nb", " a", "a ", "\udcff",
                     "x\u202ey", "a\u2069b", "x\u2029y", "ខ" * 34, None, 1):
            self.assertFalse(ST["valid"](name))
            with self.assertRaises(ValueError):
                self.docs.save(name, b"no")
        self.assertTrue(ST["valid"]("x" * 100))
        with self.assertRaises(ValueError):
            Storage("..", home=self.home)
        (self.home / "real").mkdir()
        self.path.symlink_to("real")
        with self.assertRaises(OSError):
            self.docs.save("alias.txt", b"no")
        self.assertFalse(list((self.home / "real").iterdir()))

    def test_unsafe_entry_is_never_read_or_writable(self):
        other = self.home / "other"
        other.write_bytes(b"abc")
        self.path.mkdir(mode=0o700)
        (self.path / "link").symlink_to(other)
        os.link(other, self.path / "alias")
        (self.path / "dir").mkdir()
        os.mkfifo(self.path / "pipe")
        self.assertEqual(self.docs.names(), [])
        for n in ("link", "alias", "dir", "pipe"):
            for fn in (lambda: self.docs.read(n), lambda: self.docs.size(n), lambda: self.docs.delete(n, b"abc"),
                       lambda: self.docs.save(n, b"changed", previous=b"abc"), lambda: self.docs.save(n, b"x")):
                with self.assertRaises((OSError, ValueError)):
                    fn()
        self.assertEqual(other.read_bytes(), b"abc")
        self.assertEqual(len(list(self.path.iterdir())), 4)

    def test_atomic_failure_and_stale_edits(self):
        self.docs.save("A.txt", b"one")
        with self.assertRaises(FileExistsError):
            self.docs.save("A.txt", b"two")
        with patch.object(os, "replace", side_effect=OSError):
            with self.assertRaises(OSError):
                self.docs.save("A.txt", b"two", previous=b"one")
        with self.assertRaises(ValueError):
            self.docs.delete("A.txt", b"old")
        self.assertEqual(self.docs.read("A.txt"), b"one")
        self.assertEqual([f.name for f in self.path.iterdir()], ["A.txt"])

    def test_conflicting_notes_keep_their_own_edits(self):
        self.docs.save("Talk.txt", b"v1")
        one, two = Note(self.docs, "Talk.txt"), Note(self.docs, "Talk.txt")
        one.text, two.text = "v2", "v3"
        one.save()
        with self.assertRaises(ValueError):
            two.save()
        self.assertTrue(two.dirty)
        two.title = "Copy"
        two.save()
        self.assertEqual(self.docs.names(), ["Copy.txt", "Talk.txt"])
        self.assertEqual(self.docs.read("Copy.txt"), b"v3")
        self.assertEqual(self.docs.read("Talk.txt"), b"v2")

    def test_busy_folder_fails_quickly_and_can_be_retried(self):
        with self.docs.locked(change=True):
            with self.assertRaises(BlockingIOError):
                self.docs.names()
        self.assertEqual(self.docs.names(), [])

    def test_size_entry_count_and_ownership(self):
        with self.assertRaises(ValueError):
            self.docs.save("large", bytes(ST["MAX_BYTES"] + 1))
        with self.assertRaises(ValueError):
            self.docs.read("file", ST["MAX_BYTES"] + 1)
        with patch.dict(ST["entries"].__globals__, MAX_FILES=2):
            self.docs.save("second", b"two")
            self.docs.save("First", b"one")
            self.assertEqual(self.docs.names(), ["First", "second"])
            with self.assertRaises(ValueError):
                self.docs.save("third", b"three")
            self.docs.save("First", b"new", previous=b"one")
            (self.path / "third").touch()
            with self.assertRaises(ValueError):
                self.docs.names()
        self.path.chmod(0o770)
        with self.assertRaises(ValueError):
            self.docs.names()

    def test_files_only_opens_supported_types_in_assigned_folder(self):
        self.assertEqual(FILES["editor"]("Documents", "Text.TxT"), "notes")
        self.assertEqual(FILES["editor"]("Pictures", "Test.JPEG"), "gallery")
        for folder, name in (("Documents", "run.desktop"), ("Pictures", "text.txt"), ("Downloads", "a.jpg"),
                             ("Pictures", "image.svg"), ("Documents", "data.txt.sh")):
            self.assertIsNone(FILES["editor"](folder, name))
        self.assertEqual([FILES["size_text"](n) for n in (0, 512, 2048, 1 << 20)],
                         ["0 B", "512 B", "2.0 KiB", "1.0 MiB"])


if __name__ == "__main__":
    unittest.main()
