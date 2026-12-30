# SPDX-License-Identifier: GPL-2.0-only
"""Non-root checks only. The C harness generates synthetic frames in memory."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


SOURCE = Path(__file__).resolve().parents[1] / "enroll"


class CompactSupervisor(unittest.TestCase):
    def test_fixed_exec_and_no_logging(self):
        source = (SOURCE / "supervisor.c").read_text()
        self.assertIn('"/usr/local/lib/akita/compact/enroll-client"', source)
        self.assertIn("argc != 1", source)
        self.assertIn("execve(client, argv, env)", source)
        self.assertIn("setgroups(0, NULL)", source)
        self.assertIn("PR_SET_DUMPABLE", source)
        self.assertIn("RLIMIT_CORE", source)
        self.assertIn("PIPEFS_MAGIC", source)
        self.assertNotRegex(source, r"\b(printf|puts|fprintf|perror|syslog|system|popen|getenv)\(")
        self.assertNotIn("O_CREAT", source)

    @unittest.skipUnless(shutil.which("cc") and shutil.which("make"), "Requires make and C11")
    @unittest.skipUnless(hasattr(os, "geteuid") and os.geteuid() != 0 and os.getuid() != 0,
                         "Run enrollment tests without root privileges")
    def test_frame_validation_and_linux_receiver(self):
        with tempfile.TemporaryDirectory() as work:
            targets = ["check-supervisor"]
            if sys.platform == "linux":
                targets.append("supervisor")
            result = subprocess.run(
                ["make", "-s", f"BUILD={work}", "CFLAGS=-O2", *targets], cwd=SOURCE,
                stdin=subprocess.DEVNULL, capture_output=True, timeout=40,
            )
            self.assertEqual(result.returncode, 0, "Supervisor build or synthetic fixture failed")
            self.assertFalse(result.stdout, "Fixture emitted unexpected output")
            if sys.platform == "linux":
                # Neither case can reach the privileged launcher, even with a pipe.
                for args in ([], ["--help"]):
                    result = subprocess.run(
                        [Path(work) / "enroll-supervisor", *args], stdin=subprocess.DEVNULL,
                        capture_output=True, timeout=3,
                    )
                    self.assertEqual(result.returncode, 1)
                    self.assertFalse(result.stdout or result.stderr, "Unexpected supervisor output")
