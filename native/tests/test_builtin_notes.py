# SPDX-License-Identifier: GPL-2.0-only
"""Offline Notes checks against the Documents API. No display, home or disk data."""
from pathlib import Path
import runpy
import unittest


notes = runpy.run_path(str(Path(__file__).resolve().parents[1] / "compact/apps/notes.py"))
Note = notes["Note"]


class Documents:
    """Private, in-memory storage with exclusive creation and compare-before-write."""

    def __init__(self):
        self.files = {}
        self.links = set()
        self.reads = []
        self.writes = []

    def read(self, name, limit=65536):
        self.reads.append(name)
        if name in self.links or name not in self.files or len(self.files[name]) > limit:
            raise OSError
        return self.files[name]

    def save(self, name, data, *, previous=None):
        self.writes.append((name, previous))
        if name in self.links or self.files.get(name) != previous:
            raise ValueError
        self.files[name] = data

    def delete(self, name, previous):
        if name in self.links or self.files.get(name) != previous:
            raise OSError
        del self.files[name]


class NotesTests(unittest.TestCase):
    def setUp(self):
        self.docs = Documents()
        self.note = Note(self.docs)

    def test_titles_round_trip_and_count_bytes_including_suffix(self):
        for title in ("A", "Shopping list", "សួស្តី", "🌿" * 24, "é" * 48, "a" * 96, "a.txt"):
            name = notes["filename"](title)
            self.assertEqual(name, title + ".txt")
            self.assertLessEqual(len(name.encode()), 100)
            self.assertTrue(notes["is_note"](name))
            self.docs.files[name] = b""
            self.assertEqual(Note(self.docs, name).title, title)

    def test_invalid_basename_rejected_before_reads_and_writes(self):
        for title in ("", " ", ".hidden", "../secret", "a/b", "a\\b", "/absolute", " leading",
                      "trailing ", "\tinner", "bad\x00name", "bad\x80name", "bad\u202ename",
                      "bad\u200bname", "bad\ud800name", "a" * 97, "é" * 49, "🌿" * 25):
            self.note.title = title
            with self.assertRaises(ValueError):
                self.note.save()
            with self.assertRaises(ValueError):
                Note(self.docs, title + ".txt")
        for name in ("image.png", "list.txt\n", ".txt", "no extension", 3):
            with self.assertRaises(ValueError):
                Note(self.docs, name)
        self.assertFalse(self.docs.reads or self.docs.writes)

    def test_title_search_preserves_original_spelling(self):
        names = ["Café.txt", "X.txt", "Cafe\u0301.txt", "a.png", ".private.txt", "ABC.txt"]
        self.assertEqual(notes["matches"](names, " CAFÉ "), ["Cafe\u0301.txt", "Café.txt"])
        self.assertEqual(notes["matches"](names, ""), ["ABC.txt", "Cafe\u0301.txt", "Café.txt", "X.txt"])
        self.assertEqual(notes["matches"](names, "txt"), [])

    def test_open_from_files_preserves_mixed_case_extension(self):
        self.docs.files["Readme.TxT"] = b"First"
        note = Note(self.docs, "Readme.TxT")
        self.assertEqual(note.title, "Readme")
        note.text = "Updated"
        note.save()
        self.assertEqual(self.docs.files, {"Readme.TxT": b"Updated"})

    def test_create_reopen_edit_and_delete_multiple_notes(self):
        self.assertFalse(self.note.dirty)
        self.note.title = "Lunch"
        self.note.text = "បាយ\t🥭\nTea\r\n"
        self.assertTrue(self.note.dirty)
        self.note.save()
        self.assertFalse(self.note.dirty)
        self.note.title = "Dinner"
        self.assertTrue(self.note.copy)
        self.note.save()
        self.assertEqual(self.docs.writes, [("Lunch.txt", None), ("Dinner.txt", None)])
        reopened = Note(self.docs, "Dinner.txt")
        self.assertEqual(reopened.text, "បាយ\t🥭\nTea\r\n")
        reopened.text += "Soup"
        self.assertTrue(reopened.dirty)
        with self.assertRaises(ValueError):
            reopened.delete()
        reopened.save()
        self.assertEqual(self.docs.writes[-1], ("Dinner.txt", self.docs.files["Lunch.txt"]))
        self.assertEqual(Note(self.docs, "Dinner.txt").text, reopened.text)
        reopened.delete()
        self.assertEqual(set(self.docs.files), {"Lunch.txt"})
        self.assertFalse(reopened.dirty)

    def test_blank_note_is_distinct_from_new_draft(self):
        self.note.title = "Empty"
        self.note.save()
        self.note.text = "Added"
        self.note.save()
        self.assertEqual(self.docs.writes[-1], ("Empty.txt", b""))
        self.note.text = ""
        self.note.save()
        self.note.delete()
        self.assertEqual(self.docs.files, {})

    def test_size_limits_plain_text_and_unicode(self):
        self.note.title = "Limit"
        self.note.text = "🌿" * 16384
        self.note.save()
        saved = self.docs.files["Limit.txt"]
        self.assertEqual(len(saved), 65536)
        self.assertEqual(Note(self.docs, "Limit.txt").text, self.note.text)
        for bad in (self.note.text + "a", "a\0b", "a\x7fb", "a\x1bb", "\ud800"):
            self.note.text = bad
            with self.assertRaises(ValueError):
                self.note.save()
            self.assertTrue(self.note.dirty)
            self.assertEqual(self.note.text, bad)
            self.assertEqual(self.docs.files["Limit.txt"], saved)
        for bad in (b"\xff", b"a\0b", b"\x1b", b"x" * 65537):
            with self.assertRaises(ValueError):
                notes["decode"](bad)

    def test_collision_and_failed_save_leave_draft_for_recovery(self):
        self.docs.files["Plan.txt"] = b"Existing"
        self.note.title, self.note.text = "Plan", "New plan"
        with self.assertRaises(ValueError):
            self.note.save()
        self.assertTrue(self.note.dirty)
        self.assertIsNone(self.note.name)
        self.assertEqual(self.note.text, "New plan")
        self.note.title = "Other"
        self.note.save()
        self.assertEqual(self.docs.files, {"Plan.txt": b"Existing", "Other.txt": b"New plan"})

    def test_concurrent_edit_cannot_be_overwritten_or_deleted(self):
        self.docs.files["Plan.txt"] = b"Original"
        note = Note(self.docs, "Plan.txt")
        self.docs.files["Plan.txt"] = b"External"
        with self.assertRaises(OSError):
            note.delete()
        note.text = "My changes"
        with self.assertRaises(ValueError):
            note.save()
        self.assertEqual(note.previous, b"Original")
        self.assertEqual(note.text, "My changes")
        self.assertTrue(note.dirty)
        note.title = "Copy"
        note.save()
        self.assertEqual(self.docs.files, {"Plan.txt": b"External", "Copy.txt": b"My changes"})

    def test_replaced_link_cannot_be_read_changed_or_deleted(self):
        self.docs.files["One.txt"] = b"Safe"
        note = Note(self.docs, "One.txt")
        self.docs.links.add("One.txt")
        with self.assertRaises(OSError):
            Note(self.docs, "One.txt")
        with self.assertRaises(OSError):
            note.delete()
        note.text = "My draft"
        with self.assertRaises(ValueError):
            note.save()
        self.assertEqual(note.text, "My draft")
        self.assertEqual(self.docs.files, {"One.txt": b"Safe"})


if __name__ == "__main__":
    unittest.main()
