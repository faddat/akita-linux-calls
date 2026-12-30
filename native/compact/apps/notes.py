# SPDX-License-Identifier: GPL-2.0-only
"""Session notes in the compact handset's shared Documents directory."""
import re
import unicodedata


LIMIT = 65536
PAGE = 8
INVALID_TEXT = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")


def filename(title):
    """The title is the exact stem. Never silently strip or rewrite a path."""
    if (not isinstance(title, str) or not 1 <= len(title) <= 96 or title.startswith(".") or title != title.strip()
            or "/" in title or "\\" in title
            or any(unicodedata.category(c) in {"Cc", "Cf", "Cs", "Zl", "Zp"} for c in title)
            or len(title.encode("utf-8")) > 96):
        raise ValueError("Invalid title")
    return title + ".txt"


def is_note(name):
    if not isinstance(name, str) or name[-4:].lower() != ".txt":
        return False
    try:
        filename(name[:-4])
        return True
    except ValueError:
        return False


def matches(names, query):
    def key(value):
        return unicodedata.normalize("NFC", value.casefold())

    needle = key(query.strip())
    return sorted((name for name in names if is_note(name) and needle in key(name[:-4])),
                  key=lambda name: (key(name[:-4]), name))


def decode(data):
    if len(data) > LIMIT:
        raise ValueError("Note too large")
    text = data.decode("utf-8")
    if INVALID_TEXT.search(text):
        raise ValueError("Expected plain text")
    return text


class Note:
    """A draft and its last successful snapshot. Only storage handles paths."""

    def __init__(self, store, name=None):
        if name is not None and not is_note(name):
            raise ValueError("Invalid note name")
        self.store = store
        self.name = name
        self.title = name[:-4] if name else ""
        self.previous = store.read(name, limit=LIMIT) if name else None
        self.text = self.saved_text = decode(self.previous) if name else ""

    @property
    def copy(self):
        return self.name is not None and self.title != self.name[:-4]

    @property
    def dirty(self):
        return (self.copy if self.name else bool(self.title)) or self.text != self.saved_text

    def save(self):
        # Files also opens .TXT. Preserve the original spelling on an edit.
        name = self.name if self.name and not self.copy else filename(self.title)
        data = self.text.encode("utf-8")
        if len(data) > LIMIT or INVALID_TEXT.search(self.text):
            raise ValueError("Invalid note contents")
        # A different title creates a new file. No rename or forced overwrite
        # can erase the original, including after an external edit.
        self.store.save(name, data, previous=self.previous if name == self.name else None)
        self.name, self.previous, self.saved_text = name, data, self.text

    def delete(self):
        if not self.name or self.dirty:
            raise ValueError("Save or discard edits first")
        self.store.delete(self.name, previous=self.previous)
        self.name = self.previous = None
        self.title = self.text = self.saved_text = ""


def build(ui):
    from gi.repository import Gtk, Pango

    root = Gtk.Stack()
    root.set_homogeneous(False)
    try:
        store = ui.storage("Documents")
    except (OSError, ValueError):
        return ui.label("Documents is unavailable. Reopen Notes to try again.")

    def short(text, style=""):
        item = ui.label(text, style, wrap=False)
        item.set_ellipsize(Pango.EllipsizeMode.END)
        item.set_max_width_chars(22)
        item.set_single_line_mode(True)
        return item

    def show(page):
        # Keep the live editor, selection and scroll position during a prompt.
        for child in root.get_children():
            if child is not page and child is not editor:
                child.destroy()
        if page.get_parent() is None:
            root.add(page)
        page.show_all()
        root.set_visible_child(page)

    def row(name):
        try:
            text = decode(store.read(name, limit=LIMIT))
            preview = " ".join(text.split())[:80] or "Empty note"
        except (OSError, ValueError):
            preview = "Couldn’t read this note"
        button = ui.button("", lambda: open_note(name), "card")
        if button.get_child() is not None:
            button.get_child().destroy()
        lines = ui.box(gap=2)
        lines.add(short(name[:-4], "value"))
        lines.add(short(preview, "small"))
        button.add(lines)
        button.get_accessible().set_name(name[:-4])
        return button

    def library(warning=""):
        nonlocal editor, note
        editor = note = None
        page = ui.box(gap=6)
        header = ui.box(horizontal=True)
        count = ui.label("My notes", "title")
        header.pack_start(count, True, True, 0)
        header.add(ui.button("New note", open_note, "primary"))
        page.add(header)
        page.add(ui.label("Documents · Cleared on restart", "small"))
        if warning:
            page.add(ui.label(warning, "danger"))
        try:
            names = matches(store.names(), "")
        except (OSError, ValueError):
            page.add(ui.label("Couldn’t list Documents."))
            page.add(ui.button("Try again", library))
            show(page)
            return
        if not names:
            page.add(ui.label("No notes yet. Tap New note to write a list or save an idea.", "card"))
            show(page)
            return
        count.set_text("1 note" if len(names) == 1 else f"{len(names)} notes")

        results = ui.box(gap=6)

        def display(found, start=0):
            for child in results.get_children():
                child.destroy()
            items = ui.box(gap=6)
            if not found:
                items.add(ui.label("No matching titles.", "subtle"))
            for name in found[start:start + PAGE]:
                items.add(row(name))
            results.pack_start(ui.scroll(items), True, True, 0)
            if len(found) > PAGE:
                nav = ui.box(horizontal=True)
                back = ui.button("Previous", lambda: display(found, start - PAGE))
                back.set_sensitive(start > 0)
                more = ui.button("Next", lambda: display(found, start + PAGE))
                more.set_sensitive(start + PAGE < len(found))
                nav.add(back)
                nav.pack_start(short(f"{start // PAGE + 1} / {(len(found) + PAGE - 1) // PAGE}", "small"),
                               True, True, 0)
                nav.add(more)
                results.add(nav)
            results.show_all()

        if len(names) > 1:
            search = ui.entry("Find by title")
            search.set_max_length(96)
            search.connect("changed", lambda entry: display(matches(names, entry.get_text())))
            page.add(search)
        page.pack_start(results, True, True, 0)
        display(names)
        show(page)

    def save():
        try:
            filename(note.title)
        except ValueError:
            status.set_text("Use 1–96 UTF-8 bytes. Skip slashes, outer spaces and leading dots.")
            return False
        try:
            note.save()
        except (OSError, ValueError):
            status.set_text("Couldn’t save. Your draft is here. Try a different title.")
            return False
        update()
        return True

    def confirm(action):
        deleting = action == "delete"
        page = ui.box()
        page.add(ui.label("Delete note?" if deleting else "Save changes?", "title"))
        page.add(short(note.title or "Untitled", "subtle"))

        def leave():
            nonlocal editor, note
            if action == "close":
                editor = note = None
                ui.window.close()
            else:
                library()

        def commit():
            show(editor)
            if deleting:
                try:
                    note.delete()
                except (OSError, ValueError):
                    status.set_text("Couldn’t delete. Reopen the note to check for changes.")
                    return
            elif not save():
                return
            leave()

        if deleting:
            page.add(ui.label("This removes the file from Documents.", "small"))
            page.add(ui.button("Keep note", lambda: show(editor), "primary"))
            page.add(ui.button("Delete", commit, "danger"))
        else:
            page.add(ui.button("Save copy" if note.copy else "Save", commit, "primary"))
            page.add(ui.button("Keep editing", lambda: show(editor)))
            page.add(ui.button("Discard edits", leave, "danger"))
        show(ui.scroll(page))

    def close():
        if note is None:
            return True
        if root.get_visible_child() is not editor:
            return False
        if note.dirty:
            confirm("close")
            return False
        return True

    def update():
        write.set_label("Save copy" if note.copy else "Save")
        write.set_sensitive(note.dirty)
        remove.set_sensitive(note.name is not None and not note.dirty)
        if note.copy:
            status.set_text("A new title saves a separate copy.")
        elif note.dirty:
            status.set_text(f"Unsaved · {len(note.text.encode('utf-8')):,} / 65,536 bytes")
        else:
            status.set_text(("Saved" if note.name else "New note") + " · Cleared on restart")

    def open_note(name=None):
        nonlocal editor, note, status, write, remove
        try:
            note = Note(store, name)
        except (OSError, ValueError):
            library("Couldn’t open this note. Use UTF-8 text up to 64 KiB.")
            return
        editor = ui.box(gap=6)
        controls = ui.box(gap=5, horizontal=True)
        controls.add(ui.button("Back", lambda: confirm("back") if note.dirty else library()))
        remove = ui.button("Delete", lambda: confirm("delete"), "danger")
        controls.add(remove)
        write = ui.button("Save", save, "primary")
        controls.pack_end(write, True, True, 0)
        editor.add(controls)

        title = ui.entry("Title (without .txt)")
        title.set_max_length(97)  # A long paste stays invalid rather than silently changing its title.
        title.set_text(note.title)
        title.get_accessible().set_name("Note title")
        first = ui.box(horizontal=True)
        first.add(ui.label("Title", "subtle", wrap=False))
        first.pack_start(title, True, True, 0)
        editor.add(first)
        view = Gtk.TextView()
        view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        view.set_left_margin(8)
        view.set_right_margin(8)
        view.set_top_margin(8)
        view.set_bottom_margin(8)
        view.set_pixels_below_lines(3)
        view.get_accessible().set_name("Note text")
        buffer = view.get_buffer()
        buffer.set_text(note.text)
        buffer.place_cursor(buffer.get_start_iter())
        editor.pack_start(ui.scroll(view), True, True, 0)
        status = ui.label("", "small")
        editor.add(status)

        def changed_title(entry):
            note.title = entry.get_text()
            update()

        def changed_text(source):
            note.text = source.get_text(*source.get_bounds(), True)
            update()

        def inserting(source, position, text, length):
            if (len(text) > LIMIT or INVALID_TEXT.search(text)
                    or len(note.text.encode("utf-8")) + len(text.encode("utf-8")) > LIMIT):
                source.stop_emission_by_name("insert-text")
                status.set_text("Use plain text up to 64 KiB.")

        title.connect("changed", changed_title)
        title.connect("activate", lambda _: view.grab_focus())
        buffer.connect("insert-text", inserting)
        buffer.connect("changed", changed_text)
        update()
        show(editor)
        if name is None:
            title.grab_focus()

    editor = note = status = write = remove = None
    ui.on_close(close)
    if ui.open_name is not None:
        open_note(ui.open_name)
    else:
        library()
    return root
