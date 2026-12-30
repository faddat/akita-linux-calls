# SPDX-License-Identifier: GPL-2.0-only
"""Local address book for one compact session. Opening a contact has no side effects."""

import json
import re
from typing import NamedTuple
import unicodedata


FILE = "contacts.json"
LIMIT = 65536
CAPACITY = 100


class Contact(NamedTuple):
    name: str
    phone: str = ""
    peer: str = ""


def contact(name, phone="", peer=""):
    if not all(isinstance(value, str) for value in (name, phone, peer)):
        raise ValueError("Invalid contact fields.")
    name, phone = name.strip(" "), phone.strip(" ")
    if not name or len(name) > 64 or not name.isprintable():
        raise ValueError("Enter a name of 1–64 printable characters.")
    if phone and (len(phone) > 40 or not re.fullmatch(r"\+?[\d ().-]+", phone)
                  or not any(c.isdecimal() for c in phone)):
        raise ValueError("Use up to 40 phone characters, such as +855 12 345 678.")
    if peer and not re.fullmatch("[0-9a-fA-F]{64}", peer):
        raise ValueError("The peer ID needs exactly 64 hex characters (0–9, A–F).")
    return Contact(name, phone, peer.lower())


def decode(data):
    # Each JSON row is [name, phone, peer ID]. Never silently drop a malformed row.
    if not isinstance(data, bytes) or len(data) > LIMIT:
        raise ValueError("Invalid contact file.")
    try:
        rows = json.loads(data.decode("utf-8"))
    except RecursionError:
        raise ValueError("Invalid contact file.") from None
    if not isinstance(rows, list) or len(rows) > CAPACITY:
        raise ValueError("Invalid contact list.")
    if any(not isinstance(row, list) or len(row) != 3 for row in rows):
        raise ValueError("Invalid contact row.")
    return tuple(contact(*row) for row in rows)


def matches(rows, query):
    """Keep stable row numbers even when filtering namesakes or changing the order."""
    def key(value):
        return unicodedata.normalize("NFC", value.casefold())

    needle = key(query.strip())
    found = []
    for index, row in enumerate(rows):
        if (any(needle in key(v) for v in row)
                or (needle.isdecimal() and needle in re.sub(r"\D", "", row.phone))):
            found.append(index)
    return sorted(found, key=lambda i: key(rows[i].name))


class Book:
    def __init__(self, store):
        self.store = store
        self.previous = store.read(FILE, limit=LIMIT) if FILE in store.names() else None
        self.rows = () if self.previous is None else decode(self.previous)

    def _commit(self, rows):
        if rows:
            data = json.dumps(rows, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            if len(data) > LIMIT:
                raise ValueError("Contact file is full.")
            self.store.save(FILE, data, previous=self.previous)
        else:
            self.store.delete(FILE, previous=self.previous)
            data = None
        # Keep the old snapshot if another window won the write or storage failed.
        self.previous, self.rows = data, tuple(rows)

    def save(self, row, index=None):
        row = contact(*row)
        rows = list(self.rows)
        if index is None:
            if len(rows) >= CAPACITY:
                raise ValueError("Contact list is full.")
            index = len(rows)
            rows.append(row)
        else:
            rows[index] = row
        self._commit(rows)
        return index

    def delete(self, index):
        rows = list(self.rows)
        del rows[index]
        self._commit(rows)


def build(ui):
    from gi.repository import Gdk, Gtk, Pango

    root = ui.box()
    close_guard = None
    ui.on_close(lambda: close_guard is None or close_guard())

    def column(*items, style=""):
        box = ui.box()
        for item in items:
            box.pack_start(item, False, False, 0)
        if style:
            box.set_border_width(8)
            ui.style(box, style)
        return box

    def actions(*buttons):
        bar = ui.box(horizontal=True)
        bar.set_homogeneous(True)
        for button in buttons:
            bar.pack_start(button, True, True, 0)
        return bar

    def show(body, *, top=None, bottom=None, guard=None):
        nonlocal close_guard
        close_guard = guard
        for child in root.get_children():
            child.destroy()
        if top is not None:
            root.pack_start(top, False, False, 0)
        root.pack_start(ui.scroll(body), True, True, 0)
        if bottom is not None:
            root.pack_start(bottom, False, False, 0)
        root.show_all()

    def line(text, style=""):
        label = ui.label(text, style, wrap=False)
        label.set_ellipsize(Pango.EllipsizeMode.END)
        label.set_max_width_chars(20)
        label.set_hexpand(True)
        return label

    def list_page():
        try:
            book = Book(ui.storage("Contacts"))
        except (OSError, ValueError):
            show(column(ui.label("Contacts unavailable", "title"),
                        ui.label("The address book could not be read. It was left unchanged."),
                        ui.button("Try again", list_page, "primary")))
            return
        add = ui.button("Add contact", lambda: edit(book), "primary")
        note = ui.label("Local only · Cleared on restart", "small")
        if not book.rows:
            show(column(column(ui.label("No contacts yet", "title"),
                               ui.label("Save a name with an optional phone number or Iroh peer ID."),
                               add, style="card"), note))
            return
        body = ui.box(6)

        def populate(entry):
            for child in body.get_children():
                child.destroy()
            indexes = matches(book.rows, entry.get_text())
            if not indexes:
                body.pack_start(ui.label("No matching contacts.", "subtle"), False, False, 0)
            for index in indexes:
                item = book.rows[index]
                button = ui.button("", lambda i=index: details(book, i), "card")
                if button.get_child() is not None:
                    button.get_child().destroy()
                content = ui.box(2)
                content.pack_start(line(item.name, "title"), False, False, 0)
                summary = "  ·  ".join(s for s in (item.phone, "Iroh ID" if item.peer else "") if s)
                if summary:
                    content.pack_start(line(summary, "small"), False, False, 0)
                button.add(content)
                button.get_accessible().set_name(item.name)
                body.pack_start(button, False, False, 0)
            body.show_all()

        search = ui.entry("Find a contact")
        search.set_max_length(64)
        search.connect("changed", populate)
        populate(search)
        count = len(book.rows)
        if count == CAPACITY:
            add.set_label("List full")
            add.set_sensitive(False)
        heading = actions(ui.label(f"{count} contact{'s' if count != 1 else ''}", "title"), add)
        show(body, top=column(heading, search), bottom=note)

    def details(book, index, deleting=False):
        item = book.rows[index]
        feedback = ui.label("", "small")

        def copy_id():
            try:
                clipboard = Gtk.Clipboard.get_for_display(ui.window.get_display(), Gdk.SELECTION_CLIPBOARD)
                clipboard.set_text(item.peer, -1)
                feedback.set_text("Peer ID copied to clipboard.")
            except (AttributeError, RuntimeError):
                feedback.set_text("Clipboard unavailable.")

        def remove():
            try:
                book.delete(index)
            except (OSError, ValueError):
                feedback.set_text("Couldn’t delete. Return to the list to reload.")
                return
            list_page()

        body = column(ui.label(item.name, "title"))
        if item.phone:
            body.pack_start(column(ui.label("Phone", "small"), ui.label(item.phone, "title"),
                                   style="card"), False, False, 0)
        if item.peer:
            full = ui.label(item.peer, "mono")
            full.set_line_wrap_mode(Pango.WrapMode.CHAR)
            card = column(ui.label("Iroh peer ID", "small"), full, style="card")
            if not deleting:
                card.pack_start(ui.button("Copy ID", copy_id), False, False, 0)
            body.pack_start(card, False, False, 0)
        if deleting:
            top = ui.label("Delete contact?", "title")
            footer = actions(ui.button("Cancel", lambda: details(book, index)),
                             ui.button("Delete", remove, "danger"))
            feedback.set_text("This can’t be undone.")
        else:
            top = ui.button("Back to contacts", list_page)
            footer = actions(ui.button("Delete", lambda: details(book, index, True), "danger"),
                             ui.button("Edit", lambda: edit(book, index), "primary"))
            feedback.set_text("Local only · Cleared on restart")
        show(body, top=top, bottom=column(feedback, footer))

    def edit(book, index=None, draft=None):
        original = Contact("") if index is None else book.rows[index]
        name, phone, peer = ui.entry("Name"), ui.entry("Phone number"), ui.entry("64 hex characters")
        fields = (name, phone, peer)
        name.set_input_purpose(Gtk.InputPurpose.NAME)
        phone.set_input_purpose(Gtk.InputPurpose.PHONE)
        peer.set_input_hints(Gtk.InputHints.NO_SPELLCHECK)
        # One extra character lets validation reject an overlong paste instead of saving its prefix.
        for field, text, limit in zip(fields, draft or original, (64, 40, 64)):
            field.set_max_length(limit + 1)
            field.set_text(text)
        status = ui.label("Only the name is required.", "small")

        def values():
            return tuple(field.get_text() for field in fields)

        def save():
            try:
                item = contact(*values())
            except ValueError as error:
                status.set_text(str(error))
                return
            try:
                saved = book.save(item, index)
            except (OSError, ValueError):
                status.set_text("Couldn’t save. Return to the list to reload.")
                return
            details(book, saved)

        def cancel(closing=False):
            current = values()

            def leave():
                nonlocal close_guard
                close_guard = None
                if closing:
                    ui.window.close()
                elif index is None:
                    list_page()
                else:
                    details(book, index)

            if current == original:
                if not closing:
                    leave()
                return True
            show(column(ui.label("Discard changes?", "title"),
                        ui.label("Your edits haven’t been saved."),
                        ui.button("Keep editing", lambda: edit(book, index, current), "primary"),
                        ui.button("Discard", leave, "danger")), guard=lambda: False)
            return False

        name.connect("activate", lambda *_: phone.grab_focus())
        phone.connect("activate", lambda *_: peer.grab_focus())
        peer.connect("activate", lambda *_: save())
        form = column(ui.label("Name", "small"), name, ui.label("Phone", "small"), phone,
                      ui.label("Iroh peer ID", "small"), peer)
        footer = actions(ui.button("Cancel", cancel), ui.button("Save", save, "primary"))
        show(form, top=ui.label("New contact" if index is None else "Edit contact", "title"),
             bottom=column(status, footer), guard=lambda: cancel(True))

    list_page()
    return root
