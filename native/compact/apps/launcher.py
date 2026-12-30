#!/usr/bin/python3
# SPDX-License-Identifier: GPL-2.0-only
"""GTK 3 launcher for the unprivileged, RAM-only handset session."""

import os
from pathlib import Path
import resource
import runpy
import sys

HERE = Path(__file__).resolve().parent
CATALOG = runpy.run_path(str(HERE / "catalog.py"))
STORAGE = runpy.run_path(str(HERE / "storage.py"))


def handset():
    return (os.getuid() == os.geteuid() == os.getgid() == os.getegid() == 1000
            and HERE == Path("/" + CATALOG["LIB"]) and os.environ.get("HOME") == "/home/handset"
            and os.environ.get("XDG_RUNTIME_DIR") == "/run/user/1000")


def target(name, filename=None):
    if name not in CATALOG["APP"]:
        raise ValueError("Unknown application")
    if filename is not None:
        allowed = {"notes": (".txt",), "gallery": (".png", ".jpg", ".jpeg")}
        if not STORAGE["valid"](filename) or not filename.lower().endswith(allowed.get(name, ())):
            raise ValueError("Unsupported document")
    return HERE / (name + ".py")


class UI:
    def __init__(self, application, name, filename=None, parent=None):
        path = target(name, filename)
        title = CATALOG["APP"][name][int((HERE.parent / "desk/apps.spec").is_file())]
        self.open_name = filename
        self.close_check = None
        self.child = None
        self.window = win = Gtk.ApplicationWindow(application=application, title=title)
        if parent is not None:
            win.set_transient_for(parent)
            win.set_modal(True)
            win.set_destroy_with_parent(True)
        win.set_default_size(288, 540)
        win.set_decorated(False)
        win.connect("delete-event", self.may_close)
        root = self.box(gap=0)
        win.add(root)
        bar = self.style(self.box(horizontal=True), "header")
        root.pack_start(bar, False, False, 0)
        icon = GdkPixbuf.Pixbuf.new_from_file_at_scale(str(HERE / (name + ".svg")), 30, 30, True)
        bar.pack_start(Gtk.Image.new_from_pixbuf(icon), False, False, 0)
        bar.pack_start(self.label(title, "title", wrap=False), True, True, 0)
        close = self.button("×", win.close, "close")
        close.get_accessible().set_name("Close " + title)
        bar.pack_end(close, False, False, 0)
        body = self.box(gap=0)
        body.set_border_width(10)
        root.pack_start(body, True, True, 0)
        try:
            page = runpy.run_path(str(path))["build"](self)
        except Exception:
            # A startup failure should be visible on a screen without a
            # console. Do not include exceptions or user data in the journal.
            self.close_check = None
            page = self.label("Couldn’t start this app. Close it and try again.", "danger")
        body.pack_start(page, True, True, 0)
        win.maximize()
        win.show_all()
        win.present()

    def open_app(self, name, filename=None, *, refresh=None):
        """Open a trusted editor within Files. No user path goes into argv."""
        if self.child is not None:
            self.child.window.present()
            return
        self.child = UI(self.window.get_application(), name, filename, self.window)

        def finished(_):
            self.child = None
            if refresh is not None and not self.window.in_destruction():
                refresh()

        self.child.window.connect("destroy", finished)

    def on_close(self, callback):
        self.close_check = callback

    def may_close(self, *_):
        if self.child is not None:
            self.child.window.present()
            return True
        return self.close_check is not None and self.close_check() is False

    storage = STORAGE["Storage"]

    @staticmethod
    def style(widget, style):
        for name in style.split():
            widget.get_style_context().add_class(name)
        return widget

    @staticmethod
    def box(gap=8, horizontal=False):
        axis = Gtk.Orientation.HORIZONTAL if horizontal else Gtk.Orientation.VERTICAL
        return Gtk.Box(orientation=axis, spacing=gap)

    def label(self, text, style="", wrap=True):
        label = Gtk.Label(label=text, xalign=0)
        if wrap:
            label.set_line_wrap(True)
            label.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
            label.set_max_width_chars(28)
        return self.style(label, style)

    def button(self, text, callback, style=""):
        button = Gtk.Button(label=text)
        button.connect("clicked", lambda _: callback())
        return self.style(button, style)

    @staticmethod
    def scroll(child):
        view = Gtk.ScrolledWindow()
        view.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        view.set_vexpand(True)
        view.add(child)
        return view

    @staticmethod
    def entry(placeholder):
        field = Gtk.Entry()
        field.set_placeholder_text(placeholder)
        field.get_accessible().set_name(placeholder)
        field.set_width_chars(8)
        return field


def main():
    if len(sys.argv) != 2 or sys.argv[1] not in CATALOG["APP"] or not handset():
        return 1
    os.umask(0o077)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    for key in ("G_DBUS_DEBUG", "G_MESSAGES_DEBUG", "GTK_DEBUG", "WAYLAND_DEBUG"):
        os.environ.pop(key, None)
    name = sys.argv[1]
    import gi

    global Gdk, GdkPixbuf, GLib, Gtk, Pango
    for module, version in (("Gtk", "3.0"), ("Gdk", "3.0"), ("GdkPixbuf", "2.0")):
        gi.require_version(module, version)
    from gi.repository import Gdk, GdkPixbuf, GLib, Gtk, Pango

    identifier = CATALOG["app_id"](name)
    GLib.set_prgname(identifier)
    GLib.set_application_name(CATALOG["APP"][name][0])
    app = Gtk.Application(application_id=identifier)

    def activate(application):
        window = application.get_active_window()
        if window is not None:
            window.present()
            return
        css = Gtk.CssProvider()
        css.load_from_path(str(HERE / "style.css"))
        Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), css,
                                                 Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        UI(application, name)

    app.connect("activate", activate)
    return app.run([sys.argv[0]])


if __name__ == "__main__":
    raise SystemExit(main())
