# SPDX-License-Identifier: GPL-2.0-only
"""Browse temporary handset folders. Open documents with known applications only."""

FOLDERS = ("Documents", "Pictures", "Downloads", "Music", "Videos")
LIMIT = 8 << 20
PAGE = 24


def editor(folder, name):
    if folder == "Documents" and name.lower().endswith(".txt"):
        return "notes"
    if folder == "Pictures" and name.lower().endswith((".jpg", ".jpeg", ".png")):
        return "gallery"
    return None


def size_text(n):
    if n >= 1 << 20:
        return f"{n / (1 << 20):.1f} MiB"
    if n >= 1 << 10:
        return f"{n / (1 << 10):.1f} KiB"
    return f"{n} B"


def build(ui):
    from gi.repository import Gtk, Pango

    root = ui.box(gap=0)

    def layout(heading, back=None, notice=""):
        for w in root.get_children():
            w.destroy()
        header = ui.box(horizontal=True)
        if back:
            header.add(ui.button("Back", back))
        else:
            header.pack_end(ui.button("Refresh", home), False, False, 0)
        header.pack_start(ui.label(heading, "title"), True, True, 0)
        root.pack_start(header, False, False, 4)
        root.pack_start(ui.label("Session files · Cleared on restart", "small subtle"), False, False, 4)
        page = ui.box(gap=7)
        root.pack_start(ui.scroll(page), True, True, 4)
        if notice:
            page.add(ui.label(notice, "card"))
        return page

    def line(text, tag, click):
        row = Gtk.Button()
        row.connect("clicked", lambda _: click())
        row.get_accessible().set_name(text + " " + tag)
        inside = ui.box(horizontal=True)
        label = ui.label(text, wrap=False)
        label.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        label.set_max_width_chars(18)
        inside.pack_start(label, True, True, 0)
        inside.add(ui.label(tag, "subtle small", wrap=False))
        row.add(inside)
        return row

    def home():
        page = layout("My folders")
        for folder in FOLDERS:
            try:
                count = len(ui.storage(folder).names())
                tag = f"{count} file" + ("" if count == 1 else "s")
            except (OSError, ValueError):
                tag = "Unavailable"
            page.add(line(folder, tag, lambda f=folder: listing(f)))
        page.add(ui.label("Open text notes in Documents and view photos or sketches in Pictures.", "subtle"))
        root.show_all()

    def listing(folder, offset=0, notice=""):
        page = layout(folder, home, notice)

        def again():
            listing(folder, offset)

        if folder in ("Documents", "Pictures"):
            action, app = ("Write a note", "notes") if folder == "Documents" else ("Make a sketch", "sketch")
            page.add(ui.button(action, lambda: ui.open_app(app, refresh=again), "primary"))
        try:
            store = ui.storage(folder)
            files = store.names()
            if not files:
                page.add(ui.label("This folder is empty.", "subtle"))
            if offset and offset >= len(files):
                return listing(folder, max(0, offset - PAGE), notice)
            for name in files[offset:offset + PAGE]:
                page.add(line(name, size_text(store.size(name)), lambda n=name: detail(folder, n, offset)))
            if len(files) > PAGE:
                nav = ui.box(horizontal=True)
                if offset > 0:
                    nav.add(ui.button("Previous", lambda: listing(folder, offset - PAGE)))
                if offset + PAGE < len(files):
                    nav.add(ui.button("Next", lambda: listing(folder, offset + PAGE)))
                page.add(nav)
        except (OSError, ValueError):
            page.add(ui.label("Couldn’t list these files.", "danger"))
        page.add(ui.button("Refresh", again))
        root.show_all()

    def detail(folder, name, offset, notice=""):
        def back(message=""):
            listing(folder, offset, message)

        page = layout("File details", back, notice)
        page.add(ui.label(name, "title"))
        try:
            store = ui.storage(folder)
            size = store.size(name)
        except (OSError, ValueError):
            return back("This file is unavailable.")
        page.add(ui.label(f"{folder}  ·  {size_text(size)}", "subtle"))
        app = editor(folder, name)
        if app and size <= (65536 if app == "notes" else LIMIT):
            action = "Open note" if app == "notes" else "View picture"
            page.add(ui.button(action, lambda: ui.open_app(app, name, refresh=back), "primary"))

        def remove():
            try:
                before = store.read(name, limit=LIMIT)
            except (OSError, ValueError):
                return back("Couldn’t read the file.")

            def confirm():
                try:
                    store.delete(name, before)
                except (OSError, ValueError):
                    return back("Delete failed. Check the file and try again.")
                back("File deleted.")

            prompt = layout("Delete file?", lambda: detail(folder, name, offset))
            prompt.add(ui.label(name, "title"))
            prompt.add(ui.label("You can’t undo this action."))
            prompt.add(ui.button("Delete file", confirm, "danger"))
            prompt.add(ui.button("Cancel", lambda: detail(folder, name, offset)))
            root.show_all()

        def copy():
            page = layout("Save a copy", lambda: detail(folder, name, offset))
            page.add(ui.label("New name in " + folder))
            field = ui.entry("Filename with extension")
            field.set_max_length(100)
            field.set_text(name)
            page.add(field)
            msg = ui.label("", "danger")

            def save():
                try:
                    store.save(field.get_text(), store.read(name, limit=LIMIT))
                except (OSError, ValueError):
                    msg.set_text("Choose a new, short filename. Check the original still exists.")
                    return
                back("Copy saved.")

            page.add(ui.button("Save copy", save, "primary"))
            page.add(msg)
            root.show_all()
            field.grab_focus()

        if size <= LIMIT:
            page.add(ui.button("Save a copy", copy))
            page.add(ui.button("Delete…", remove, "danger"))
        else:
            page.add(ui.label("Manage files over 8 MiB in the desktop app pack."))
        root.show_all()

    home()
    return root
