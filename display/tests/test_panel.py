# SPDX-License-Identifier: GPL-2.0-only
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from panel import parse


class PanelToken(unittest.TestCase):
    def test_known_label(self):
        self.assertEqual(parse(b"exynos_drm.panel_name=google-ak3b.80801e\n"), "google-ak3b.80801e")
        self.assertEqual(parse(b"exynos_drm.panel_name=google-ak3a\r\n"), "google-ak3a")

    def test_do_not_accept_extra_data_or_partial_matches(self):
        valid = b"exynos_drm.panel_name=google-ak3b.80801e"
        for bad in (b"", valid * 2, valid + b"\n" + valid, b"unrelated " + valid, valid + b"f",
                    b"exynos_drm.panel_name=google-ak3c.80801e", b"\xff"):
            with self.assertRaises(ValueError):
                parse(bad)
