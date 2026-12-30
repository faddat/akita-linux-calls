# SPDX-License-Identifier: GPL-2.0-only
"""Offline checks for the fixed app set and image viewer."""

from configparser import ConfigParser
from pathlib import Path
import runpy
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


ROOT = Path(__file__).resolve().parents[1] / "compact/apps"
APP = runpy.run_path(str(ROOT / "launcher.py"))
CAT = APP["CATALOG"]
GALLERY = runpy.run_path(str(ROOT / "gallery.py"))


class CatalogTests(unittest.TestCase):
    def test_catalog_is_complete_and_desktop_actions_are_literal(self):
        programs = set("calc clock contacts files gallery guide notes settings sketch terminal".split())
        self.assertEqual(programs, set(CAT["APP"]))
        for pack in (False, True):
            files = CAT["additions"](pack=pack)
            for source, mode in files.values():
                self.assertEqual(mode, 0o644)
                if isinstance(source, Path):
                    self.assertEqual(source.resolve(strict=True), source)
                    self.assertTrue(0 < source.stat().st_size < 1 << 20)
            labels = set()
            for name in programs:
                app_id = CAT["app_id"](name)
                entry = files["usr/share/applications/" + app_id + ".desktop"][0]
                parsed = ConfigParser(interpolation=None, strict=True)
                parsed.read_string(entry.decode("ascii"))
                main = parsed["Desktop Entry"]
                self.assertEqual(main["Exec"].split(), ["/usr/bin/python3", "-IB",
                                                        "/" + CAT["LIB"] + "/launcher.py", name])
                self.assertEqual(main["Type"], "Application")
                self.assertEqual(main["Terminal"], "false")
                self.assertIn("Mobile;", main["X-Purism-FormFactor"])
                self.assertEqual(main["Name"], CAT["APP"][name][int(pack)])
                self.assertIn(main["Icon"].lstrip("/"), files)
                self.assertNotIn(main["Name"], labels)
                labels.add(main["Name"])
                self.assertEqual(files[CAT["LIB"] + "/" + name + ".py"][0], APP["target"](name))
                self.assertTrue(callable(runpy.run_path(str(APP["target"](name)))["build"]))

    def test_favorites_and_pack_names(self):
        for wifi in (False, True):
            favorites, adaptive = CAT["preferences"](wifi=wifi)
            self.assertEqual(len(favorites), 2 if wifi else 3)
            self.assertIn("org.manjaro.MobileGuide.desktop", favorites)
            self.assertLess(set(favorites), set(adaptive))
            self.assertEqual(len(adaptive), len(CAT["APP"]))
        self.assertIn(b"Name=Pocket Files\n", CAT["desktop"]("files", pack=True))
        self.assertIn(b"Name=Files\n", CAT["desktop"]("files"))

    def test_untrusted_names_are_never_modules_or_arguments(self):
        for name in ("../", "notes.py", "launcher", "storage", "gallery -h", "calc\n"):
            with self.assertRaises(ValueError):
                APP["target"](name)
            with self.assertRaises(ValueError):
                CAT["app_id"](name)
        for app, item in (("gallery", "../test.jpg"), ("notes", "bad.png"),
                          ("gallery", "photo.svg"), ("terminal", "cmd.txt"), ("notes", "a.txt\0")):
            with self.assertRaises(ValueError):
                APP["target"](app, item)
        for app, item in (("notes", "Guide.TXT"), ("gallery", "To see.JPEG")):
            self.assertEqual(APP["target"](app, item), APP["target"](app))

    def test_only_local_handset_may_start(self):
        self.assertFalse(APP["handset"]())
        with patch.dict(APP["handset"].__globals__, HERE=Path("/" + CAT["LIB"])):
            env = {"HOME": "/home/handset", "XDG_RUNTIME_DIR": "/run/user/1000"}
            with patch.dict("os.environ", env):
                ids = [self.enterContext(patch("os." + field, return_value=1000))
                       for field in ("getuid", "geteuid", "getgid", "getegid")]
                self.assertTrue(APP["handset"]())
                for item in ids:
                    item.return_value = 0
                    self.assertFalse(APP["handset"]())
                    item.return_value = 1000
                with patch.dict("os.environ", HOME="/root"):
                    self.assertFalse(APP["handset"]())


class PictureTests(unittest.TestCase):
    def test_formats_require_both_extension_and_signature(self):
        png, jpeg = b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff"
        self.assertEqual(GALLERY["image_type"]("a.JPEG", jpeg), "jpeg")
        self.assertEqual(GALLERY["image_type"]("Sketch 01.png", png), "png")
        for name, blob in (("a.JPEG", png), ("a.png", b"<svg/>"), ("a.svg", png), ("a.txt", jpeg)):
            with self.assertRaises(ValueError):
                GALLERY["image_type"](name, blob)

    def test_decoder_limits(self):
        self.assertEqual(GALLERY["scaled"](4000, 3000, 1024), (1024, 768))
        self.assertEqual(GALLERY["scaled"](1, 8000, 50), (1, 50))
        for w, h in ((8193, 2), (8192, 8192), (0, 80), (-1, 3), (4000, 4001)):
            with self.assertRaises(ValueError):
                GALLERY["scaled"](w, h, 80)

    def decode(self, dimensions, *, name=None):
        loader = Mock()
        image = loader.get_pixbuf.return_value
        image.get_width.return_value, image.get_height.return_value = 800, 500
        lib = SimpleNamespace(PixbufLoader=Mock())
        lib.PixbufLoader.new_with_type.return_value = loader
        source = Mock()
        source.read.return_value = b"\x89PNG\r\n\x1a\n"
        def signal(event, callback):
            self.assertEqual(event, "size-prepared")
            for w, h in dimensions:
                callback(loader, w, h)
        loader.connect.side_effect = signal
        with patch.object(runpy, "run_path", return_value={"scene": lambda t: b"<svg/>"}) as sample:
            _, original = GALLERY["load"](lib, source, name)
        lib.PixbufLoader.new_with_type.assert_called_once_with("svg" if name is None else "png")
        if name is None:
            source.read.assert_not_called()
        else:
            sample.assert_not_called()
            source.read.assert_called_once_with(name, limit=8 << 20)
        loader.close.assert_called_once()
        return original

    def test_identical_repeated_signal_in_manjaros_svg_loader(self):
        self.assertEqual(self.decode([(800, 500)] * 2), (800, 500))
        self.assertEqual(self.decode([(1600, 1000)], name="test.png"), (1600, 1000))
        for signals in ([], [(800, 500), (1001, 500)], [(0, 100), (800, 500)], [(8300, 2)]):
            with self.assertRaises(ValueError):
                self.decode(signals)


if __name__ == "__main__":
    unittest.main()
