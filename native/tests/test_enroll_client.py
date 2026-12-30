# SPDX-License-Identifier: GPL-2.0-only
"""Offline checks of the separate first-boot client, with generated inputs only."""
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
class Client(unittest.TestCase):
    def build(self, target, directory):
        subprocess.run(["make", "-s", f"BUILD={directory}", "CFLAGS=-O2", target],
                       cwd=SOURCE, stdin=subprocess.DEVNULL, check=True, timeout=45)

    def test_frames_and_wrong_endpoints(self):
        with tempfile.TemporaryDirectory() as build:
            self.build("check-client", build)
            result = subprocess.run([Path(build) / "check-client"], capture_output=True,
                                    stdin=subprocess.DEVNULL, timeout=10)
            self.assertEqual(result.returncode, 0)
            self.assertFalse(result.stdout or result.stderr, "fixture emitted unexpected output")

    @unittest.skipUnless(available("pangocairo"), "Headless layout check requires PangoCairo")
    def test_setup_render_is_distinct(self):
        with tempfile.TemporaryDirectory() as build:
            self.build("preview", build)
            before = (Path(build) / "preview.png").read_bytes()
            self.build("client-preview", build)
            after = (Path(build) / "client-preview.png").read_bytes()
            self.assertTrue(before != after, "Setup and demo rendered the same UI")
            self.assertEqual(before[:24], after[:24])
            self.assertTrue(before == (Path(build) / "preview.png").read_bytes())
            labels = (Path(build) / "client-preview").read_bytes()
            self.assertTrue(b"Set temporary PIN" in labels)
            self.assertTrue(b"Cancel to leave Linux locked." in labels)
            self.assertFalse(b"Confirm and discard" in labels)

    @unittest.skipUnless(available("gtk+-3.0", "pangocairo"), "GTK3 development files unavailable")
    def test_explicit_build_only(self):
        with tempfile.TemporaryDirectory() as build:
            self.build("all", build)
            demo = Path(build) / "akita-enroll-demo"
            client = Path(build) / "akita-enroll-client"
            self.assertFalse(client.exists())
            before = demo.read_bytes()
            self.build("client", build)
            self.assertTrue(before == demo.read_bytes())
            self.assertFalse(b"Set temporary PIN" in before)
            self.assertFalse(b"Confirm and discard" in client.read_bytes())

    def test_no_ambient_endpoint_or_command_line_mode(self):
        subprocess.run(["cc", "-std=c11", "-Wall", "-Wextra", "-Werror", "-DAKITA_FIRST_BOOT",
                        "-fsyntax-only", "demo.c", "client.c", "entry.c"],
                       cwd=SOURCE, stdin=subprocess.DEVNULL, check=True, timeout=15)
        bootstrap = (SOURCE / "demo.c").read_text()
        self.assertIn("argc != 1", bootstrap)
        self.assertIn("getuid() != 1000", bootstrap)
        self.assertIn('strcmp(dir, "/run/user/1000")', bootstrap)
        self.assertIn('strcmp(name, "wayland-0")', bootstrap)
        endpoint = (SOURCE / "client.c").read_text()
        for guard in ("SO_PEERCRED", "peer.pid != getppid()", "peer.uid != 0",
                      "SOCK_SEQPACKET", "AF_UNIX", "SHUT_RD", "FD_CLOEXEC"):
            self.assertIn(guard, endpoint)
        self.assertNotRegex(endpoint, r"\b(socket|connect|bind|open|read|recv|exec\w*|system)\(")
        self.assertNotRegex(endpoint, r"\b(printf|puts|fprintf|perror|syslog|g_print|g_message)\(")
