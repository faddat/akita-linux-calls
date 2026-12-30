# SPDX-License-Identifier: GPL-2.0-only
"""A pocket sketchbook. Only an explicit save writes a picture."""

from collections import deque
from math import isqrt
from struct import pack
from zlib import compress, crc32


# Two samples per logical pixel keep the fine pen smooth in the phone preview.
WIDTH, HEIGHT = 512, 536
PAPER = b"\xff\xff\xff"
BLANK = PAPER * (WIDTH * HEIGHT)
PALETTE = {
    "Ink": bytes.fromhex("182a43"),
    "Jade": bytes.fromhex("008664"),
    "Blue": bytes.fromhex("255ae5"),
    "Rose": bytes.fromhex("ce315b"),
    "Gold": bytes.fromhex("e18b0e"),
}
PENS = {"Fine": 2, "Medium": 5, "Bold": 11}
HISTORY = 10


def filename(title):
    if not isinstance(title, str):
        raise ValueError("Invalid title")
    if title.lower().endswith(".png"):
        title = title[:-4]
    if (
        not title
        or title.startswith(".")
        or title != title.strip()
        or not title.isprintable()
        or "/" in title
        or "\\" in title
        or len(title.encode()) > 96
    ):
        raise ValueError("Invalid title")
    return title + ".png"


def suggestion(names):
    taken = set(names)
    return next(
        f"Sketch {n:02}"
        for n in range(1, len(taken) + 2)
        if f"Sketch {n:02}.png" not in taken
    )


def png(pixels):
    """Encode one opaque RGB canvas with filter 0 on each scanline."""

    def chunk(kind, data):
        return pack(">I", len(data)) + kind + data + pack(">I", crc32(kind + data))

    stride = WIDTH * 3
    rows = b"".join(
        b"\0" + pixels[i : i + stride] for i in range(0, len(pixels), stride)
    )
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", pack(">IIBBBBB", WIDTH, HEIGHT, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", compress(rows, 3))
        + chunk(b"IEND", b"")
    )


class Canvas:
    """One undo per gesture. Never retain a list of motion events."""

    def __init__(self):
        self.pixels = bytearray(BLANK)
        self.before = None
        self.saved = BLANK
        self.past = deque(maxlen=HISTORY)
        self.future = deque(maxlen=HISTORY)

    @property
    def dirty(self):
        return self.saved != self.pixels

    def begin(self, x, y, color, pen):
        if self.before is not None:
            return
        if color != PAPER and color not in PALETTE.values():
            raise ValueError("Unknown ink")
        self.radius = PENS[pen]
        self.stamp = []
        for dy in range(-self.radius, self.radius + 1):
            dx = isqrt(self.radius**2 - dy**2)
            self.stamp.append((dy, dx, color * (2 * dx + 1)))
        self.before = bytes(self.pixels)
        self.last = None
        self.move(x, y)

    def move(self, x, y):
        if self.before is None:
            return
        if not (0 <= x < WIDTH / 2 and 0 <= y < HEIGHT / 2):
            self.last = None
            return
        x, y = int(x * 2), int(y * 2)
        if self.last == (x, y):
            return
        x0, y0 = self.last or (x, y)
        self.last = (x, y)
        dx, dy = x - x0, y - y0
        steps = max(1, max(abs(dx), abs(dy)) // max(1, self.radius // 2))
        for n in range(1, steps + 1):
            cx, cy = x0 + dx * n // steps, y0 + dy * n // steps
            for offset, half, ink in self.stamp:
                row = cy + offset
                if 0 <= row < HEIGHT:
                    left = max(0, cx - half)
                    count = 3 * (min(WIDTH, cx + half + 1) - left)
                    start = 3 * (row * WIDTH + left)
                    self.pixels[start : start + count] = ink[:count]

    def end(self, cancel=False):
        if self.before is None:
            return
        if cancel:
            self.pixels[:] = self.before
        elif self.before != self.pixels:
            self.past.append(self.before)
            self.future.clear()
        self.before = None

    def clear(self):
        if self.before is None and self.pixels != BLANK:
            self.past.append(bytes(self.pixels))
            self.future.clear()
            self.pixels[:] = BLANK

    def undo(self, redo=False):
        src, dest = (self.future, self.past) if redo else (self.past, self.future)
        if self.before is None and src:
            dest.append(bytes(self.pixels))
            self.pixels[:] = src.pop()

    def save(self, store, title):
        if self.before is not None or self.pixels == BLANK:
            raise ValueError("No finished drawing")
        name = filename(title)
        data = bytes(self.pixels)
        store.save(name, png(data))
        self.saved = data
        return name


def build(ui):
    from gi.repository import GdkPixbuf, GLib, Gtk

    canvas = Canvas()
    root = Gtk.Stack()
    root.set_homogeneous(False)
    board = ui.box(gap=6)
    root.add(board)
    status = ui.label("", "small")
    palette = ui.box(gap=4, horizontal=True)
    palette.set_homogeneous(True)
    board.add(palette)
    surface = Gtk.EventBox()
    surface.set_halign(Gtk.Align.CENTER)
    surface.set_valign(Gtk.Align.CENTER)
    image = Gtk.Image()
    surface.add(image)
    surface.get_accessible().set_name("Drawing paper")
    board.pack_start(surface, True, True, 0)
    board.add(status)
    color = "Ink"
    pen = "Fine"
    swatches = {}
    pending = False
    origin = None

    def redraw(*_):
        nonlocal pending
        pending = False
        pixbuf = GdkPixbuf.Pixbuf.new_from_bytes(
            GLib.Bytes.new(bytes(canvas.pixels)),
            GdkPixbuf.Colorspace.RGB,
            False,
            8,
            WIDTH,
            HEIGHT,
            WIDTH * 3,
        )
        image.set_from_pixbuf(
            pixbuf.scale_simple(WIDTH // 2, HEIGHT // 2, GdkPixbuf.InterpType.BILINEAR)
        )
        return False

    def queue_preview():
        nonlocal pending
        if not pending:
            pending = True
            surface.add_tick_callback(redraw)

    def update():
        blank = canvas.pixels == BLANK
        undo.set_sensitive(bool(canvas.past))
        redo.set_sensitive(bool(canvas.future))
        clear.set_sensitive(not blank)
        save.set_sensitive(not blank)
        for name, button in swatches.items():
            style = button.get_style_context()
            if name == color:
                style.add_class("primary")
            else:
                style.remove_class("primary")
        width.set_label(pen)
        state = "Draw on paper" if blank else "Unsaved" if canvas.dirty else "Saved"
        status.set_text(f"{color}  ·  {PENS[pen]} px  ·  {state}")

    def start(_, x, y):
        nonlocal origin
        origin = x, y
        canvas.begin(x, y, PALETTE.get(color, PAPER), pen)
        queue_preview()

    def drag(_, dx, dy):
        if origin is not None:
            canvas.move(origin[0] + dx, origin[1] + dy)
            queue_preview()

    def finish(cancel=False):
        nonlocal origin
        origin = None
        canvas.end(cancel)
        update()
        queue_preview()

    def release(gesture, dx, dy):
        drag(gesture, dx, dy)
        finish()

    # GestureDrag handles both single-finger sequences and primary mouse drags.
    surface.gesture = Gtk.GestureDrag.new(surface)
    surface.gesture.connect("drag-begin", start)
    surface.gesture.connect("drag-update", drag)
    surface.gesture.connect("drag-end", release)
    surface.gesture.connect("cancel", lambda *_: finish(True))

    def choose(name):
        nonlocal color
        color = name
        update()

    def cycle():
        nonlocal pen
        sizes = list(PENS)
        pen = sizes[(sizes.index(pen) + 1) % len(sizes)]
        update()

    def step(redo=False):
        canvas.undo(redo)
        finish()

    def show(page):
        old = root.get_visible_child()
        if page is not board:
            root.add(page)
            page.show_all()
        root.set_visible_child(page)
        if old is not None and old is not board:
            old.destroy()

    def back():
        show(board)
        update()

    def confirm(closing):
        if origin is not None:
            finish()
        page = ui.box()
        page.set_valign(Gtk.Align.CENTER)
        page.add(ui.label("Discard sketch?" if closing else "Clear paper?", "title"))
        page.add(
            ui.label(
                "Unsaved changes will be lost."
                if closing
                else "You can undo this. Saved pictures will stay in Gallery."
            )
        )

        def accept():
            if closing:
                ui.on_close(lambda: True)
                ui.window.close()
            else:
                canvas.clear()
                back()
                queue_preview()

        page.add(ui.button("Keep drawing", back, "primary"))
        page.add(ui.button("Discard" if closing else "Clear", accept, "danger"))
        show(page)

    def close():
        if canvas.pixels != BLANK and canvas.dirty:
            confirm(True)
            return False
        return True

    def export():
        if origin is not None:
            finish()
        page = ui.box()
        title = ui.entry("Picture name")
        title.get_accessible().set_name("Picture name")
        message = ui.label("Find this PNG in Gallery until restart.", "small")
        try:
            title.set_text(suggestion(ui.storage("Pictures").names()))
        except (OSError, ValueError):
            message.set_text("Pictures unavailable. Try again.")

        def submit():
            text = title.get_text()
            try:
                filename(text)
            except ValueError:
                message.set_text(
                    "Use 1–96 UTF-8 bytes. Skip slashes, outer spaces and leading dots."
                )
                return
            try:
                name = canvas.save(ui.storage("Pictures"), text)
            except FileExistsError:
                message.set_text("Name in use. Choose another.")
                return
            except (OSError, ValueError):
                message.set_text(
                    "Couldn’t save. Check space in Pictures and try again."
                )
                return
            done = ui.box()
            done.set_valign(Gtk.Align.CENTER)
            done.add(ui.label("Saved to Pictures", "title"))
            result = ui.label(name, "mono")
            result.set_max_width_chars(20)
            done.add(result)
            done.add(ui.label("Open in Gallery. Pictures are cleared on restart."))
            done.add(ui.button("Done", back, "primary"))
            show(ui.scroll(done))

        title.connect("activate", lambda _: submit())
        page.add(title)
        page.add(ui.button("Save PNG", submit, "primary"))
        page.add(message)
        page.add(ui.button("Cancel", back))
        show(ui.scroll(page))

    def swatch(ink):
        # A light rim keeps the darker inks visible on the navy buttons.
        rgba = bytearray()
        for y in range(-11, 12):
            for x in range(-11, 12):
                distance = x * x + y * y
                if distance > 121:
                    rgba.extend(b"\0" * 4)
                else:
                    rgba.extend((ink if distance <= 90 else PAPER) + b"\xff")
        return GdkPixbuf.Pixbuf.new_from_bytes(
            GLib.Bytes.new(bytes(rgba)),
            GdkPixbuf.Colorspace.RGB,
            True,
            8,
            23,
            23,
            23 * 4,
        )

    for name, ink in PALETTE.items():
        button = ui.button("", lambda n=name: choose(n))
        button.set_image(Gtk.Image.new_from_pixbuf(swatch(ink)))
        button.set_always_show_image(True)
        button.get_accessible().set_name(name)
        swatches[name] = button
        palette.add(button)

    undo = ui.button("Undo", step)
    redo = ui.button("Redo", lambda: step(True))
    clear = ui.button("Clear", lambda: confirm(False))
    width = ui.button(pen, cycle)
    width.get_accessible().set_description("Tap to change stroke width")
    swatches["Eraser"] = ui.button("Erase", lambda: choose("Eraser"))
    save = ui.button("Save", export, "primary")
    for group in ((undo, redo, clear), (width, swatches["Eraser"], save)):
        row = ui.box(gap=5, horizontal=True)
        row.set_homogeneous(True)
        for control in group:
            row.add(control)
        board.add(row)

    ui.on_close(close)
    update()
    redraw()
    return root
