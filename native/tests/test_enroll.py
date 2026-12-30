# SPDX-License-Identifier: GPL-2.0-only
"""Build isolated disposable fixtures. No actual GTK session, PIN or accounts."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


SOURCE = Path(__file__).resolve().parents[1] / "enroll"


def available(*modules):
    return shutil.which("pkg-config") and subprocess.run(
        ["pkg-config", "--exists", *modules], timeout=5
    ).returncode == 0


@unittest.skipUnless(shutil.which("cc") and shutil.which("make"), "Requires make and a C compiler")
class Enrollment(unittest.TestCase):
    def build(self, target, directory):
        subprocess.run(["make", "-s", f"BUILD={directory}", "CFLAGS=-O2", target],
                       cwd=SOURCE, stdin=subprocess.DEVNULL, check=True, timeout=45)

    def test_state_machine_and_pipe(self):
        # The C fixture generates all test data in memory and uses real child processes.
        with tempfile.TemporaryDirectory() as build:
            self.build("check", build)
            result = subprocess.run([Path(build) / "check"], capture_output=True,
                                    stdin=subprocess.DEVNULL, timeout=10)
            self.assertEqual(result.returncode, 0)
            self.assertFalse(result.stdout or result.stderr, "fixture emitted unexpected output")

    @unittest.skipUnless(available("pangocairo"), "Headless layout check requires PangoCairo")
    def test_masked_keypad_render_and_hit_targets(self):
        with tempfile.TemporaryDirectory() as build:
            self.build("preview", build)
            png = (Path(build) / "preview.png").read_bytes()
            self.assertEqual(png[:8], b"\x89PNG\r\n\x1a\n")
            self.assertEqual([int.from_bytes(png[i:i + 4], "big") for i in (16, 20)], [1080, 800])

    @unittest.skipUnless(available("gtk+-3.0", "pangocairo"), "GTK3 development files unavailable")
    def test_build_without_running_wayland_client(self):
        with tempfile.TemporaryDirectory() as build:
            self.build("all", build)
            self.assertTrue((Path(build) / "akita-enroll-demo").is_file())

    def test_no_credential_input_widgets_or_account_changes(self):
        ui = (SOURCE / "gtk.c").read_text()
        demo = (SOURCE / "demo.c").read_text()
        self.assertIn("argc != 1", demo)
        self.assertIn('setenv("GDK_BACKEND", "wayland"', demo)
        self.assertIn("NO_AT_BRIDGE", demo)
        self.assertIn("GDK_TOUCH_MASK", ui)
        self.assertIn("focus-out-event", ui)
        self.assertNotRegex(ui, r"gtk_(entry|clipboard|text_view)|key-press-event|button-press-event")
        code = "\n".join((SOURCE / name).read_text() for name in (
            "demo.c", "entry.c", "gtk.c", "panel.c", "session.c"
        ))
        self.assertNotRegex(code, r"chpasswd|passwd\b|systemctl|gsettings|--unlocked|\bexec\w*\(|\bsystem\(")
        self.assertNotRegex(code, r"\b(printf|puts|fprintf|perror|syslog|g_print|g_message)\(")
