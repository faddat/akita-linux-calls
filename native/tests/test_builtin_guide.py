# SPDX-License-Identifier: GPL-2.0-only
"""Check the offline help without a graphical session or handset."""

from pathlib import Path
import runpy
import unittest
from unittest.mock import mock_open, patch


APPS = Path(__file__).resolve().parents[1] / "compact/apps"
GUIDE = runpy.run_path(str(APPS / "guide.py"))
LIB = "/usr/local/lib/akita/compact"
PACK = LIB + "/desk/apps.spec"
USB = LIB + "/ncm.py"
WIFI = LIB + "/wlan/client.py"
SILENT = "/usr/local/lib/akita/mm-chat/voice_demo.py"


def installed(mode, *paths):
    read = mock_open(read_data=mode or b"")
    if mode is None:
        read.side_effect = FileNotFoundError
    with patch("builtins.open", read), patch("os.path.isfile", paths.__contains__):
        pages = GUIDE["current"]()
    read.assert_called_once_with("/etc/akita-compact-mode", "rb")
    return pages


def text(pages):
    return "\n".join(part for cards in pages.values() for card in cards for part in card)


class GuideTests(unittest.TestCase):
    def test_index_matches_grid_and_fits_handset(self):
        for pack in (False, True):
            pages = GUIDE["topics"]("virt", pack=pack, silent=True)
            index = "\n".join(pages)
            for key, names in GUIDE["APPS"].items():
                if key != "guide":
                    self.assertIn(names[int(pack)], index)
            self.assertEqual(len(pages), 8 if pack else 7)
            for title, cards in pages.items():
                with self.subTest(page=title):
                    self.assertLessEqual(len(title), 28)
                    self.assertTrue(1 <= len(cards) <= 5)
                    for heading, body in cards:
                        self.assertTrue(0 < len(heading) <= 24)
                        self.assertTrue(0 < len(body) <= 150)

    def test_first_session_examples(self):
        help_text = text(installed(b"akita\n"))
        for step in ("8–12", "Set temporary PIN", "Swipe up", "RAM", "Restarting clears",
                     "chat identity", "Save PNG", "Available RAM", "pwd", "+10s", "Add contact"):
            self.assertIn(step, help_text)
        name = runpy.run_path(str(APPS / "notes.py"))["filename"]("Picnic")
        self.assertIn(name, help_text)
        self.assertEqual(runpy.run_path(str(APPS / "files.py"))["editor"]("Documents", name), "notes")
        calc = runpy.run_path(str(APPS / "calc.py"))
        state = calc["Calculator"]()
        for key in "20+15%=":
            state = calc["press"](state, key)
        self.assertIn("20 + 15 % = to see the total, " + state.display, help_text)

    def test_app_pack_is_optional(self):
        for mode in (b"virt\n", b"akita\n"):
            self.assertNotIn("Full app pack", installed(mode))
            self.assertNotIn("Mac", text(installed(mode)))
            pages = installed(mode, PACK)
            self.assertIn("Full app pack", pages)
            for step in ("authorized Mac", "Start Here", "before PIN setup", "never needs your PIN"):
                self.assertIn(step, text(pages))

    def test_paired_preview_and_optional_silent_call(self):
        regular = text(installed(b"virt\n", USB, WIFI))
        silent = text(installed(b"virt\n", SILENT))
        self.assertIn("Mobile Chat", regular)
        self.assertNotIn("Call Preview", regular)
        self.assertNotIn("Tap Answer", regular)
        self.assertNotIn("169.254", regular)
        self.assertNotIn("Turn off Wi-Fi", regular)
        for variant in (regular, silent):
            for step in ("Exchange preview invites", "30 seconds", "Connect on just one phone",
                         "Your ID", "Friend’s ID", "Accept", "Decline", "Delivered", "Disconnect"):
                self.assertIn(step, variant)
        for step in ("Call Preview", "25 seconds", "Test frames received", "No sound plays"):
            self.assertIn(step, silent)

    def test_pixel_and_unknown_profiles_avoid_preview_prompts(self):
        for mode in (b"akita\n", b"virt\nextra", b"", None):
            help_text = text(installed(mode, SILENT))
            for step in ("Copy invite", "Friend’s invite", "unverified", "separate working phone"):
                self.assertIn(step, help_text)
            for step in ("preview invites", "Call Preview", "Tap Answer", "169.254", "Turn off Wi-Fi"):
                self.assertNotIn(step, help_text)

    def test_pixel_network_features_are_independent(self):
        usb = text(installed(b"akita\n", USB))
        wifi = text(installed(b"akita\n", WIFI))
        self.assertIn("169.254.42.1", usb)
        self.assertNotIn("169.254", wifi)
        self.assertIn("Turn off Wi-Fi", wifi)
        self.assertNotIn("Turn off Wi-Fi", usb)


if __name__ == "__main__":
    unittest.main()
