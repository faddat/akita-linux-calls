import tempfile
import unittest
from pathlib import Path

from display.diagnose import report


class DiagnoseTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, rel, contents):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(contents, encoding="utf-8")
        return path

    def test_simpledrm_and_goodix_are_reported_without_event_data(self):
        driver = self.root / "bus/platform/drivers/simple-framebuffer"
        driver.mkdir(parents=True)
        (self.root / "class/drm/card0/device").mkdir(parents=True)
        (self.root / "class/drm/card0/device/driver").symlink_to(driver)
        self.write("class/drm/card0-HDMI-A-1/status", "connected\n")
        self.write("class/drm/card0-HDMI-A-1/modes", "1080x2400\n")

        touch_driver = self.root / "bus/spi/drivers/goodix_berlin_spi"
        touch_driver.mkdir(parents=True)
        (self.root / "class/input/event4/device").mkdir(parents=True)
        (self.root / "class/input/event4/device/driver").symlink_to(touch_driver)
        self.write("class/input/event4/device/name", "Goodix Berlin Capacitive TouchScreen\n")

        result = report(self.root)
        self.assertNotIn("DRM card0-HDMI-A-1:", result)
        self.assertIn("DRM card0: simple-framebuffer", result)
        self.assertIn("connected; modes: 1080x2400", result)
        self.assertIn("Goodix Berlin", result)
        self.assertIn("goodix_berlin_spi", result)

    def test_no_devices_is_clear(self):
        result = report(self.root)
        self.assertIn("no probed card devices", result)
        self.assertIn("no probed touch event device", result)

    def test_mode_and_name_output_is_bounded_and_filters_non_touch_input(self):
        (self.root / "class/drm/card0").mkdir(parents=True)
        connector = self.root / "class/drm/card0-eDP-1"
        connector.mkdir()
        self.write("class/drm/card0-eDP-1/status", "connected")
        self.write("class/drm/card0-eDP-1/modes", "\n".join(["1080x2400"] * 30))
        self.write("class/input/event0/device/name", "gpio-keys")
        result = report(self.root)
        self.assertLess(len(result.split("modes: ", 1)[1].splitlines()[0]), 105)
        self.assertNotIn("gpio-keys", result)


if __name__ == "__main__":
    unittest.main()
