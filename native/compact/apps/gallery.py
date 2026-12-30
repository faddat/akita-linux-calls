# SPDX-License-Identifier: GPL-2.0-only
"""A bounded viewer for local PNG and JPEG files plus a built-in illustration."""

from pathlib import Path
import runpy

SUFFIXES = (".png", ".jpeg", ".jpg")
LIMIT = 8 << 20


def image_type(name, data):
    if name.lower().endswith(".png") and data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if name.lower().endswith((".jpg", ".jpeg")) and data.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    raise ValueError("Unsupported image")


def scaled(w, h, edge):
    if min(w, h) < 1 or max(w, h) > 8192 or w * h > 16_000_000:
        raise ValueError("Unsupported image size")
    return max(1, round(w * edge / max(w, h))), max(1, round(h * edge / max(w, h)))


def load(pixbuf, source, name):
    if name is None:
        # Only the bundled drawing uses the SVG renderer. Never autodetect
        # or interpret a document from Pictures as markup.
        path = Path(__file__).resolve().with_name("landscape.py")
        data = runpy.run_path(str(path))["scene"](3)
        kind = "svg"
    else:
        data = source.read(name, limit=LIMIT)
        kind = image_type(name, data)
    dims = set()

    def prepare(loader, width, height):
        try:
            output = scaled(width, height, min(1024, max(width, height)))
        except ValueError:
            dims.add(None)
            loader.set_size(1, 1)
            return
        # The installed librsvg loader can report the same dimensions
        # twice. Keep rejecting conflicting sizes and invalid dimensions.
        dims.add((width, height))
        loader.set_size(*output)

    loader = pixbuf.PixbufLoader.new_with_type(kind)
    loader.connect("size-prepared", prepare)
    try:
        loader.write(data)
    finally:
        loader.close()
    image = loader.get_pixbuf()
    if len(dims) != 1 or None in dims or image is None or max(image.get_width(), image.get_height()) > 1024:
        raise ValueError("Unsupported image")
    return image.apply_embedded_orientation(), dims.pop()


def build(ui):
    from gi.repository import GdkPixbuf, GLib, Gtk, Pango

    root = ui.box()
    try:
        source = ui.storage("Pictures")
    except (ValueError, OSError):
        return ui.label("Pictures is unavailable.", "danger")
    state = {"name": ui.open_name, "zoom": False}
    title = ui.label("", "title", wrap=False)
    title.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
    title.set_max_width_chars(20)
    root.add(title)
    frame = Gtk.ScrolledWindow()
    frame.set_hexpand(True)
    frame.set_vexpand(True)
    frame.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
    picture = Gtk.Image()
    frame.add(picture)
    root.pack_start(frame, True, True, 0)
    info = ui.label("", "small")
    root.add(info)
    row = ui.box(horizontal=True, gap=5)
    row.set_homogeneous(True)
    root.add(row)

    def show_image(*_):
        image = state.get("image")
        if image is None:
            picture.clear()
            return
        w, h = image.get_width(), image.get_height()
        width = max(1, frame.get_allocated_width() - 10)
        height = max(1, frame.get_allocated_height() - 10)
        ratio = min(width / w, height / h)
        factor = min(3.0 if state["zoom"] else 1.0, ratio * (2.5 if state["zoom"] else 1))
        size = (max(1, round(w * factor)), max(1, round(h * factor)))
        if state.get("size") != size:
            state["size"] = size
            picture.set_from_pixbuf(image.scale_simple(*size, GdkPixbuf.InterpType.BILINEAR))

    def zoom_image():
        state["zoom"] = not state["zoom"]
        zoom.set_label("Fit" if state["zoom"] else "Zoom")
        show_image()

    def refresh(step=0):
        current = state["name"]
        items = []
        try:
            items = [n for n in source.names() if n.lower().endswith(SUFFIXES)] + [None]
            if current not in items:
                raise FileNotFoundError
            index = (items.index(current) + step) % len(items)
            state.update(image=None, size=None, name=items[index], zoom=False)
            title.set_text(items[index] or "Jade Summit")
            image, (w, h) = load(GdkPixbuf, source, items[index])
            state["image"] = image
            kind = "Pictures" if items[index] else "Sample"
            info.set_text(f"{index + 1} of {len(items)}    ·    {kind}    ·    {w} × {h}")
            zoom.set_label("Zoom")
            zoom.set_sensitive(True)
            prev.set_sensitive(len(items) > 1)
            forward.set_sensitive(len(items) > 1)
        except (OSError, GLib.Error, ValueError):
            state["image"] = None
            if current not in items:
                state["name"] = None
                title.set_text("Pictures")
            info.set_text("Couldn’t open this picture. Try a PNG or JPEG of up to 8 MiB and 16 MP.")
            zoom.set_sensitive(False)
            prev.set_sensitive(True)
            forward.set_sensitive(True)
        show_image()
        for adj in (frame.get_hadjustment(), frame.get_vadjustment()):
            adj.set_value(0)

    prev = ui.button("Previous", lambda: refresh(-1))
    zoom = ui.button("Zoom", zoom_image, "primary")
    forward = ui.button("Next", lambda: refresh(1))
    for item in (prev, zoom, forward):
        row.add(item)
    frame.connect("size-allocate", show_image)
    bottom = ui.box(horizontal=True)
    root.add(bottom)
    bottom.pack_start(ui.button("Make a sketch", lambda: ui.open_app("sketch", refresh=latest)),
                      True, True, 0)
    bottom.add(ui.button("Refresh", lambda: latest()))

    def latest():
        try:
            photos = sorted(n for n in source.names() if n.lower().endswith(SUFFIXES))
            state["name"] = photos[-1] if photos else None
        except (OSError, ValueError):
            state["name"] = None
        refresh()

    root.add(ui.label("Pictures are cleared on restart.", "subtle small"))
    if ui.open_name is None:
        latest()
    else:
        refresh()
    return root
