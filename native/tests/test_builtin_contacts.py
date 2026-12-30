# SPDX-License-Identifier: GPL-2.0-only
"""Exercise the compact address book without GTK, real files or a network."""

import json
from pathlib import Path
import runpy
import unittest


app = runpy.run_path(str(Path(__file__).resolve().parents[1] / "compact/apps/contacts.py"))
Book, Contact, contact = app["Book"], app["Contact"], app["contact"]
FILE, LIMIT, CAPACITY = app["FILE"], app["LIMIT"], app["CAPACITY"]
ID = "0123456789abcdef" * 4


class Store:
    def __init__(self):
        self.files = {"unrelated.txt": b"untouched"}
        self.writes = 0

    def names(self):
        return list(self.files)

    def read(self, name, limit=65536):
        value = self.files[name]
        if len(value) > limit:
            raise ValueError("too large")
        return value

    def save(self, name, data, *, previous=None):
        if self.files.get(name) != previous:
            raise OSError("changed")
        self.files[name] = data
        self.writes += 1

    def delete(self, name, previous):
        if self.files[name] != previous:
            raise ValueError("changed")
        del self.files[name]
        self.writes += 1


class Contacts(unittest.TestCase):
    def test_name_only_phone_only_id_only_and_both(self):
        self.assertEqual(contact("  សុភា  "), Contact("សុភា"))
        self.assertEqual(contact("Kai", " +855 12 345 678 "), Contact("Kai", "+855 12 345 678"))
        self.assertEqual(contact("Nia", peer=ID.upper()), Contact("Nia", "", ID))
        self.assertEqual(contact("Zoë", "(012) 345-678", ID), Contact("Zoë", "(012) 345-678", ID))

    def test_reject_ambiguous_id_shortened_id_and_invite(self):
        for invalid in (ID[:-1], ID + "a", ID + " ", " " + ID, ID + "\n", ID.replace("0", "０"),
                        ID[:-1] + "g", "mm1." + "A" * 72, None, 1, True):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                contact("Nia", peer=invalid)

    def test_reject_bad_fields_before_writing(self):
        store = Store()
        book = Book(store)
        for name in ("", "   ", "A" * 65, "bad\0name", "bad\nname", "a\u202eb", "\ud800", 123, []):
            with self.subTest(name=name), self.assertRaises(ValueError):
                book.save(Contact(name))
        for number in ("+", "()", "123\n", "tel:555", "1+2", "1" * 41, "123;*456", False):
            with self.subTest(number=number), self.assertRaises(ValueError):
                book.save(Contact("Name", number))
        self.assertEqual(store.writes, 0)
        self.assertEqual(book.rows, ())

    def test_create_edit_reopen_delete_and_remove_last_file(self):
        store = Store()
        book = Book(store)
        self.assertEqual(store.writes, 0)
        index = book.save(contact("Sam", "012 345 678"))
        book.save(contact("Sam", peer=ID))
        self.assertEqual(book.save(contact("ខ្មែរ"), index), index)
        self.assertEqual(Book(store).rows, (Contact("ខ្មែរ"), Contact("Sam", "", ID)))
        self.assertIn("ខ្មែរ".encode(), store.files[FILE])
        book.delete(index)
        self.assertEqual(Book(store).rows, (Contact("Sam", "", ID),))
        book.delete(0)
        self.assertEqual(store.files, {"unrelated.txt": b"untouched"})
        self.assertIsNone(book.previous)
        self.assertEqual(book.save(contact("Fresh")), 0)
        self.assertEqual(Book(store).rows, (Contact("Fresh"),))

    def test_search_and_sort_retain_real_indexes_for_namesakes(self):
        rows = (contact("Zoe", "+855 12-555"), contact("Ána", peer=ID), contact("zoe", "123"), contact("Ben"))
        matches = app["matches"]
        self.assertEqual(matches(rows, ""), [3, 0, 2, 1])
        self.assertEqual(matches(rows, " ZOE "), [0, 2])
        self.assertEqual(matches(rows, "ÁNA"), [1])
        self.assertEqual(matches(rows, "A\u0301na"), [1])
        self.assertEqual(matches(rows, "85512555"), [0])
        self.assertEqual(matches(rows, "ABCDEF"), [1])
        self.assertEqual(matches(rows, "123"), [2, 1])
        self.assertEqual(matches(rows, "absent"), [])

    def test_invalid_or_oversize_files_block_rewrites(self):
        for data in (b"", b"\xff", b"[", b"{}", b"[[]]", b'["abc"]', b'[[1,2,3]]',
                     b'[["ok","",""],["bad","","partial"]]', b'[["\\udfff","",""]]',
                     b"[" * 3000 + b"]" * 3000, b"[]" + b" " * LIMIT,
                     json.dumps([["A", "", ""]] * (CAPACITY + 1)).encode()):
            store = Store()
            store.files[FILE] = data
            with self.assertRaises(ValueError):
                Book(store)
            self.assertEqual(store.writes, 0)
            self.assertEqual(store.files[FILE], data)

    def test_full_book_still_allows_edits_and_deletion(self):
        store = Store()
        book = Book(store)
        for i in range(CAPACITY):
            book.save(contact("🌿" * 64, "𝟙" * 40, f"{i:064x}"))
        self.assertLessEqual(len(store.files[FILE]), LIMIT)
        self.assertEqual(Book(store).rows, book.rows)
        with self.assertRaises(ValueError):
            book.save(contact("Extra"))
        self.assertEqual(store.writes, CAPACITY)
        book.save(contact("Updated"), 0)
        book.delete(1)
        self.assertEqual(book.save(contact("Replacement")), CAPACITY - 1)

    def test_stale_book_cannot_create_edit_or_delete_over_newer_data(self):
        store = Store()
        empty = Book(store)
        Book(store).save(contact("First"))
        with self.assertRaises(OSError):
            empty.save(contact("Second"))
        self.assertEqual(empty.rows, ())
        stale = Book(store)
        newer = Book(store)
        newer.save(contact("Changed"), 0)
        with self.assertRaises(OSError):
            stale.save(contact("Overwrite"), 0)
        with self.assertRaises(ValueError):
            stale.delete(0)
        self.assertEqual(stale.rows, (Contact("First"),))
        self.assertEqual(app["decode"](stale.previous), stale.rows)
        self.assertEqual(Book(store).rows, newer.rows)
        self.assertEqual(store.writes, 2)

    def test_updates_require_original_bytes_even_if_json_format_differs(self):
        store = Store()
        store.files[FILE] = b' [ [ "Sam", "", "" ] ]\n'
        book = Book(store)
        book.save(contact("Jo"), 0)
        self.assertEqual(Book(store).rows, (Contact("Jo"),))


if __name__ == "__main__":
    unittest.main()
