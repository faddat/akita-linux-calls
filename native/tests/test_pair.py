# SPDX-License-Identifier: GPL-2.0-only
"""Check separate credential, kernel and RAM-root selection without starting VMs."""
import contextlib
import io
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import lab
import pair


class PairTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.first, self.second, self.out = [Path(temp.name) / n for n in ("first", "second", "mixed")]
        for directory in (self.first, self.second):
            directory.mkdir(mode=0o700)
            manifest = []
            for name in sorted(pair.ALL):
                path = directory / name
                path.parent.mkdir(exist_ok=True)
                path.write_text(f"ssh-ed25519 {directory.name}-{name}\n")
                path.chmod(0o600)
                manifest.append(f"{pair.digest(path)}  {name}\n")
            (directory / "SHA256SUMS").write_text("".join(manifest))

    def test_separate_inputs_and_client_keys(self):
        with contextlib.redirect_stdout(io.StringIO()):
            pair.pair(self.first, self.second, self.out)
        config = (self.out / "ssh_config").read_text()
        for n, root in zip(lab.NAMES, (self.first, self.second)):
            target = lab.guest_dir(self.out, n)
            self.assertEqual(config.count(f'IdentityFile "{target}/client"'), 2)
            for name in pair.COMMON:
                self.assertEqual((target / name).read_bytes(), (root / name).read_bytes())
        (self.out / "two/client").unlink()
        with self.assertRaises(ValueError):
            lab.require_private(self.out)

    def test_mismatched_input_rolls_back_only_our_output(self):
        (self.second / "Image").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "Checksum mismatch"):
            pair.pair(self.first, self.second, self.out)
        self.assertFalse(self.out.exists())
        self.out.mkdir()
        with self.assertRaises(FileExistsError):
            pair.pair(self.first, self.second, self.out)
        self.assertTrue(self.out.is_dir())

    def test_rejects_mixed_or_untrusted_manifests(self):
        with self.assertRaises(ValueError):
            pair.pair(self.first, self.first, self.out)
        with (self.second / "SHA256SUMS").open("a") as manifest:
            manifest.write("0" * 64 + "  ../client\n")
        with self.assertRaises(ValueError):
            pair.pair(self.first, self.second, self.out)
        self.assertFalse(self.out.exists())
