# SPDX-License-Identifier: GPL-2.0-only
"""Check the built-in launcher art without GTK or a rendering dependency."""

from pathlib import Path
import unittest
import xml.etree.ElementTree as ET


ICONS = Path(__file__).resolve().parents[1] / "compact/apps/icons"
NAMES = "calc notes contacts files terminal settings gallery guide clock audio maps sketch".split()
SVG = "{http://www.w3.org/2000/svg}"
SHAPES = {
    SVG + "rect": {"x", "y", "width", "height", "rx"},
    SVG + "circle": {"cx", "cy", "r"},
    SVG + "ellipse": {"cx", "cy", "rx", "ry"},
    SVG + "path": {"d"},
}
PAINT = {"fill", "stroke", "stroke-width", "stroke-linecap", "stroke-linejoin"}


class BuiltinIcons(unittest.TestCase):
    def test_complete_family(self):
        self.assertCountEqual((p.stem for p in ICONS.glob("*.svg")), NAMES)
        colors = set()
        for name in NAMES:
            with self.subTest(icon=name):
                path = ICONS / (name + ".svg")
                self.assertFalse(path.is_symlink())
                source = path.read_bytes()
                self.assertLess(len(source), 4096)
                self.assertNotIn(b"<!DOCTYPE", source)
                self.assertNotIn(b"<?", source)
                root = ET.fromstring(source)
                self.assertEqual(root.tag, SVG + "svg")
                self.assertEqual(
                    root.attrib, {"width": "64", "height": "64", "viewBox": "0 0 64 64"}
                )
                self.assertGreaterEqual(len(root), 5)
                self.assertEqual(root[0].tag, SVG + "title")
                self.assertTrue(
                    root[0].text and not root[0].attrib and not len(root[0])
                )
                for tile in root[1:3]:
                    self.assertEqual(tile.tag, SVG + "rect")
                    self.assertGreaterEqual(float(tile.attrib["rx"]), 12)
                colors.add(root[2].attrib["fill"].lower())
                for shape in root[1:]:
                    self.check_shape(shape)
        self.assertEqual(len(colors), len(NAMES))

    def check_shape(self, shape):
        self.assertIn(shape.tag, SHAPES)
        self.assertFalse(len(shape) or shape.text)
        self.assertLessEqual(set(shape.attrib), SHAPES[shape.tag] | PAINT)
        for attr, value in shape.attrib.items():
            if attr in ("fill", "stroke"):
                self.assertRegex(value, r"^(none|#[0-9a-fA-F]{6})$")
            elif attr == "d":
                self.assertRegex(value, r"^[Mm][MmLlVvHhAaCcQqSsTtZz0-9., +-]+$")
            elif attr in ("stroke-linecap", "stroke-linejoin"):
                self.assertEqual(value, "round")
            else:
                self.assertTrue(0 <= float(value) <= 64)


if __name__ == "__main__":
    unittest.main()
