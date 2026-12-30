# SPDX-License-Identifier: GPL-2.0-only
"""Exercise Sketch without GTK, a display or the handset's home directory."""

from pathlib import Path
import runpy
import struct
import unittest
import zlib


sketch = runpy.run_path(
    str(Path(__file__).resolve().parents[1] / "compact/apps/sketch.py")
)
Canvas = sketch["Canvas"]
WIDTH, HEIGHT = sketch["WIDTH"], sketch["HEIGHT"]
INK, BLUE = sketch["PALETTE"]["Ink"], sketch["PALETTE"]["Blue"]
PAPER, BLANK = sketch["PAPER"], sketch["BLANK"]


def pixel(canvas, x, y):
    start = 3 * (y * WIDTH + x)
    return canvas.pixels[start : start + 3]


def tap(canvas, x, y, color=INK, pen="Fine"):
    canvas.begin(x, y, color, pen)
    canvas.end()


class Drawing(unittest.TestCase):
    def test_fast_diagonal_is_continuous_and_one_undo(self):
        c = Canvas()
        c.begin(0, 0, BLUE, "Fine")
        c.move(255.5, 255.5)
        c.end()
        for i in range(WIDTH):
            self.assertEqual(pixel(c, i, i), BLUE)
        self.assertEqual(pixel(c, 0, 40), PAPER)
        self.assertTrue(c.dirty)
        c.undo()
        self.assertFalse(c.dirty)
        self.assertEqual(c.pixels, BLANK)
        c.undo(redo=True)
        self.assertEqual(pixel(c, 40, 40), BLUE)

    def test_clipped_dabs_at_corners_and_out_of_bounds(self):
        c = Canvas()
        for x in (0, WIDTH - 1):
            for y in (0, HEIGHT - 1):
                tap(c, x / 2, y / 2, pen="Bold")
                self.assertEqual(pixel(c, x, y), INK)
        self.assertEqual(len(c.pixels), len(BLANK))
        c.begin(10, 100, BLUE, "Fine")
        for pos in (-1, 1e200, float("nan"), float("inf")):
            c.move(pos, 100)
        c.move(200, 100)
        c.end()
        self.assertEqual(pixel(c, 400, 200), BLUE)
        self.assertEqual(pixel(c, 200, 200), PAPER)
        self.assertEqual(len(c.pixels), len(BLANK))

    def test_eraser_cancel_clear_and_history_branches(self):
        c = Canvas()
        tap(c, 30, 30, BLUE, "Bold")
        c.begin(32, 32, INK, "Fine")
        c.end(cancel=True)
        self.assertEqual(pixel(c, 64, 64), BLUE)
        tap(c, 30, 30, PAPER)
        self.assertEqual(pixel(c, 60, 60), PAPER)
        self.assertEqual(pixel(c, 65, 60), BLUE)
        c.undo()
        tap(c, 0, 0, PAPER)  # A no-op doesn't drop redo.
        self.assertEqual(len(c.future), 1)
        c.clear()
        self.assertEqual(c.pixels, BLANK)
        self.assertFalse(c.future)
        c.undo()
        self.assertEqual(pixel(c, 60, 60), BLUE)
        tap(c, 0, 0)
        self.assertFalse(c.future)

    def test_motion_and_history_are_bounded(self):
        c = Canvas()
        c.begin(0, 25, INK, "Medium")
        for i in range(2000):
            c.move(i % 60, 25)
        c.end()
        self.assertEqual(len(c.past), 1)
        for i in range(40):
            tap(c, 50, 50, BLUE if i % 2 else INK)
        self.assertEqual(len(c.past), sketch["HISTORY"])
        for _ in range(40):
            c.undo()
        self.assertEqual(len(c.future), sketch["HISTORY"])
        self.assertEqual(len(c.pixels), len(BLANK))


class Pictures:
    def __init__(self):
        self.files = {}

    def save(self, name, data, *, previous=None):
        if previous is not None:
            raise AssertionError("Sketch must create a new file")
        if name in self.files:
            raise FileExistsError
        self.files[name] = data


class Export(unittest.TestCase):
    def test_title_and_suggestions(self):
        filename = sketch["filename"]
        self.assertEqual(filename("Waterfall.PNG"), "Waterfall.png")
        self.assertEqual(len(filename("画" * 32).encode()), 100)
        for title in (
            None,
            "",
            ".png",
            ".hidden",
            " x",
            "x ",
            "x .png",
            "x/y",
            "x\\y",
            "a\0b",
            "a\nb",
            "a\u202eb",
            "画" * 33,
        ):
            with self.subTest(title=title), self.assertRaises(ValueError):
                filename(title)
        self.assertEqual(
            sketch["suggestion"](["Sketch 01.png", "Sketch 03.png"]), "Sketch 02"
        )

    def test_export_decodes_to_exact_rgb_and_valid_crcs(self):
        c, store = Canvas(), Pictures()
        tap(c, 10, 40)
        tap(c, 90, 210, BLUE, "Medium")
        self.assertEqual(c.save(store, "Sea"), "Sea.png")
        self.assertFalse(c.dirty)
        data = store.files["Sea.png"]
        self.assertIsInstance(data, bytes)
        self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n")
        pos = 8
        chunks = {}
        for expected in (b"IHDR", b"IDAT", b"IEND"):
            length, kind = struct.unpack_from(">I4s", data, pos)
            self.assertEqual(kind, expected)
            end = pos + 8 + length
            self.assertEqual(
                struct.unpack_from(">I", data, end)[0], zlib.crc32(data[pos + 4 : end])
            )
            chunks[kind] = data[pos + 8 : end]
            pos = end + 4
        self.assertEqual(pos, len(data))
        self.assertEqual(chunks[b"IEND"], b"")
        self.assertEqual(
            struct.unpack(">IIBBBBB", chunks[b"IHDR"]), (WIDTH, HEIGHT, 8, 2, 0, 0, 0)
        )
        rows = zlib.decompress(chunks[b"IDAT"])
        stride = 3 * WIDTH + 1
        self.assertEqual(len(rows), stride * HEIGHT)
        self.assertEqual(rows[::stride], bytes(HEIGHT))
        self.assertEqual(
            b"".join(rows[i + 1 : i + stride] for i in range(0, len(rows), stride)),
            c.pixels,
        )

    def test_no_blank_partial_or_overwritten_export(self):
        c, store = Canvas(), Pictures()
        with self.assertRaises(ValueError):
            c.save(store, "Empty")
        c.begin(8, 8, INK, "Fine")
        with self.assertRaises(ValueError):
            c.save(store, "Partial")
        c.end()
        self.assertFalse(store.files)
        c.save(store, "A")
        previous = store.files["A.png"]
        tap(c, 100, 100)
        with self.assertRaises(FileExistsError):
            c.save(store, "A.png")
        self.assertEqual(store.files["A.png"], previous)
        self.assertTrue(c.dirty)
        self.assertEqual(pixel(c, 200, 200), INK)
        c.undo()
        self.assertFalse(c.dirty)


if __name__ == "__main__":
    unittest.main()
