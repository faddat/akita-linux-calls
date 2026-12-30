# SPDX-License-Identifier: GPL-2.0-only
"""Check the standalone GNOME Web guide without a browser or network."""

from pathlib import Path
import unittest
from xml.etree import ElementTree


PAGE = Path(__file__).resolve().parents[1] / "apps/start/index.html"


class StartPageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # This small HTML document uses explicit end tags and self-closing
        # void elements so malformed nesting also fails the offline check.
        cls.page = ElementTree.parse(PAGE).getroot()
        cls.text = " ".join("".join(cls.page.find("body").itertext()).split())
        cls.css = cls.page.findtext("head/style")

    def test_no_external_resources_or_executable_content(self):
        policy = self.page.find("head/meta[@http-equiv='Content-Security-Policy']")
        directives = {part.strip() for part in policy.get("content").split(";")}
        self.assertIn("default-src 'none'", directives)
        self.assertIn("style-src 'unsafe-inline'", directives)
        self.assertIn("base-uri 'none'", directives)
        self.assertIn("form-action 'none'", directives)
        for node in self.page.iter():
            self.assertNotIn(node.tag, {
                "script", "iframe", "object", "embed", "link", "base", "form", "button", "input", "image", "use"
            })
            self.assertNotEqual(node.get("http-equiv", "").lower(), "refresh")
            for key, value in node.attrib.items():
                self.assertFalse(key.lower().startswith("on"), key)
                self.assertNotIn(key, {"src", "srcset", "ping", "style", "action", "poster"})
                self.assertNotRegex(value, r"(?i)url\s*\(|://|^//")
                if key == "href":
                    self.assertEqual(node.tag, "a")
                    self.assertRegex(value, r"^#[a-z][a-z0-9-]*$")
        self.assertNotRegex(self.css, r"(?i)@import|url\s*\(|@font-face")

    def test_links_and_accessible_names_have_real_targets(self):
        ids = [node.get("id") for node in self.page.iter() if node.get("id")]
        self.assertEqual(len(ids), len(set(ids)))
        links = self.page.findall(".//a")
        self.assertTrue(links)
        for link in links:
            self.assertTrue(link.text.strip())
            self.assertIn(link.get("href")[1:], ids)
        for node in self.page.iter():
            for name in node.get("aria-labelledby", "").split():
                self.assertIn(name, ids)
        for icon in self.page.iter("svg"):
            self.assertEqual(icon.get("aria-hidden"), "true")
            self.assertTrue(icon.get("viewBox"))

    def test_actual_launcher_names_and_search_tips(self):
        primary = {node.text for node in self.page.findall(".//li/div/strong")}
        self.assertEqual(primary, {"Files", "Console", "Settings", "Calculator", "Text Editor", "Notes"})
        other = {name.strip() for row in self.page.iter("dd") for name in row.text.split(",")}
        self.assertEqual(other, {
            "Mobile Settings", "Web", "Maps", "Contacts", "Chats", "Calls", "Camera", "Image Viewer", "Music", "Clapper"
        })
        for phrase in ("Search apps", "Show All Apps", "terminal", "swipe up", "PIN"):
            self.assertIn(phrase, self.text)

    def test_ram_and_offline_limits(self):
        for phrase in ("Manjaro ARM", "offline", "RAM", "temporary", "carrier service", "emergency calls"):
            self.assertIn(phrase, self.text)
        self.assertRegex(self.text.lower(), r"restart.*powering off.*clears")

    def test_adaptive_page_allows_zoom(self):
        self.assertEqual(self.page.get("lang"), "en")
        viewport = self.page.find("head/meta[@name='viewport']").get("content")
        self.assertIn("width=device-width", viewport)
        self.assertNotRegex(viewport, r"maximum-scale|user-scalable")
        self.assertIn("prefers-color-scheme: dark", self.css)
        self.assertIn("@media (min-width:", self.css)


if __name__ == "__main__":
    unittest.main()
