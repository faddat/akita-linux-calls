# SPDX-License-Identifier: GPL-2.0-only
"""Offline tests of the macOS build recipe. Cargo and the helper never run."""

from hashlib import sha256
import importlib.util
import io
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

if sys.version_info < (3, 11):
    raise unittest.SkipTest("The macOS recipe requires tomllib")

SCRIPT = Path(__file__).resolve().parents[1] / "build/build-mac.py"
spec = importlib.util.spec_from_file_location("mac_build", SCRIPT)
mac = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mac)


class MacBuildTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_exact_lock_delta_and_pin(self):
        lock = (mac.TRANSPORT / "Cargo.lock").read_text()
        local = mac.local_lock(lock)
        self.assertEqual(
            local.replace(mac.LOCK_ENTRY, mac.LOCK_ENTRY + mac.REGISTRY), lock
        )
        self.assertEqual(len(lock.splitlines()) - len(local.splitlines()), 2)
        for invalid in (
            lock.replace(mac.CHECKSUM, "0" * 64),
            lock.replace(mac.LOCK_ENTRY, ""),
            lock + mac.LOCK_ENTRY + mac.REGISTRY,
        ):
            with self.assertRaises(ValueError):
                mac.local_lock(invalid)

    def test_bad_archive_rejected_before_extraction(self):
        archive = self.root / "bad.crate"
        archive.write_bytes(b"corrupt")
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            mac.polling_source(archive, self.root)
        self.assertEqual(list(self.root.iterdir()), [archive])

    @unittest.skipUnless(
        hasattr(tarfile, "data_filter"), "requires tarfile data filter"
    )
    def test_only_monitor_changes_in_private_copy(self):
        archive = self.root / "dummy.crate"
        with tarfile.open(archive, "w:gz") as package:
            for name in ("noop.rs", "bsd.rs", "actor.rs"):
                contents = name.encode()
                info = tarfile.TarInfo(f"{mac.CRATE}/src/netmon/{name}")
                info.size = len(contents)
                package.addfile(info, io.BytesIO(contents))
        before = archive.read_bytes()
        with patch.object(mac, "CHECKSUM", sha256(before).hexdigest()):
            mac.polling_source(archive, self.root)
        monitor = self.root / "polling-netwatch/src/netmon"
        self.assertEqual((monitor / "bsd.rs").read_text(), "noop.rs")
        self.assertEqual((monitor / "noop.rs").read_text(), "noop.rs")
        self.assertEqual((monitor / "actor.rs").read_text(), "actor.rs")
        self.assertEqual(archive.read_bytes(), before)

    def test_failed_test_run_cleans_up_without_publishing(self):
        with (
            patch.object(mac.sys, "platform", "darwin"),
            patch.object(mac, "prepare", return_value=self.root),
            patch.object(
                mac.subprocess, "check_output", return_value="aarch64-apple-darwin"
            ),
            patch.object(
                mac.subprocess,
                "run",
                side_effect=[None, subprocess.CalledProcessError(1, "cargo")],
            ) as cargo,
        ):
            with self.assertRaises(subprocess.CalledProcessError):
                mac.build(self.root)
        self.assertEqual(list(self.root.iterdir()), [])
        self.assertEqual(
            [c.args[0][1] for c in cargo.call_args_list], ["build", "test"]
        )
        for invocation in cargo.call_args_list:
            args = invocation.args[0]
            self.assertIn("--offline", args)
            self.assertIn("--locked", args)
            self.assertEqual(args[args.index("--jobs") + 1], "2")
            self.assertEqual(invocation.kwargs["env"]["CARGO_NET_OFFLINE"], "true")

    def test_existing_output_preserved(self):
        output = self.root / "akita-iroh"
        output.write_bytes(b"existing")
        with patch.object(mac.sys, "platform", "darwin"), self.assertRaises(ValueError):
            mac.build(self.root)
        self.assertEqual(output.read_bytes(), b"existing")


if __name__ == "__main__":
    unittest.main()
