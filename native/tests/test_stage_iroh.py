# SPDX-License-Identifier: GPL-2.0-only
"""Fixture-only checks. No sudo, live root, sockets, audio or ELF execution."""

from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
import os
from pathlib import Path
import stat
import struct
import tempfile
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parents[1]
spec = spec_from_file_location("stage_iroh", HERE / "stage-iroh.py")
stage = module_from_spec(spec)
spec.loader.exec_module(stage)


def fixture_elf():
    data = bytearray(4096)
    data[:7] = b"\x7fELF\x02\x01\x01"
    struct.pack_into("<HHIQQ", data, 16, 2, 183, 1, 0x400100, 64)
    struct.pack_into("<HHH", data, 52, 64, 56, 2)
    struct.pack_into("<IIQQQQQQ", data, 64, 1, 5, 0, 0x400000, 0, 4096, 4096, 4096)
    return data


class Staging(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.root = self.base / "root"
        self.bin = self.root / "usr/local/bin"
        self.lib = self.root / "usr/local/lib/akita/iroh"
        self.bin.mkdir(parents=True)
        self.lib.parent.mkdir(parents=True)
        self.marker = self.root / "etc/systemd/system/akita-access.service"
        self.marker.parent.mkdir(parents=True)
        self.marker.write_text("existing service")
        self.client = self.base / "client"
        self.client.mkdir()
        self.names = {"app.py", "voice.py", "headset.py", "session.py", "lan.py", "style.css"}
        for name in self.names | {"identity", "secret", "peer", ".env", "extra.py"}:
            (self.client / name).write_text(name)
            (self.client / name).chmod(0o644)
        self.binary = self.base / "helper"
        self.binary.write_bytes(fixture_elf())
        self.binary.chmod(0o755)
        self.env = {
            "AKITA_IROH_BINARY": str(self.binary),
            "AKITA_IROH_SHA256": sha256(self.binary.read_bytes()).hexdigest(),
        }
        self.command = ["mksquashfs", str(self.root), str(self.base / "image"), "-noappend"]
        client = patch.object(stage, "CLIENT", self.client)
        client.start()
        self.addCleanup(client.stop)
        self.initial = self.tree()

    def tree(self):
        return set(self.root.rglob("*"))

    def check_clean(self):
        self.assertEqual(self.tree(), self.initial)
        self.assertEqual(self.marker.read_text(), "existing service")

    def test_default_and_explicit_pack(self):
        def pack(args):
            self.assertEqual(args, self.command)
            if not enabled:
                self.check_clean()
                return 0
            binary = self.bin / "akita-iroh"
            wrapper = self.bin / "akita-iroh-lan"
            self.assertEqual(self.tree() - self.initial,
                             {self.lib, binary, wrapper} | {self.lib / n for n in self.names})
            self.assertEqual(binary.read_bytes(), self.binary.read_bytes())
            self.assertIn('lan.py "$@" --binary /usr/local/bin/akita-iroh', wrapper.read_text())
            self.assertNotIn("START", wrapper.read_text())
            for node in (self.lib, binary, wrapper):
                self.assertEqual(stat.S_IMODE(node.stat().st_mode), 0o755)
            for name in self.names:
                node = self.lib / name
                self.assertEqual(node.read_text(), name)
                self.assertEqual(stat.S_IMODE(node.stat().st_mode), 0o644)
            return 0

        with patch.object(stage.subprocess, "call", side_effect=pack) as run:
            for enabled in (False, True, False):
                with patch.dict(os.environ, self.env if enabled else {}, clear=True):
                    self.assertEqual(stage.main(self.command), 0)
                self.check_clean()
            self.assertEqual(run.call_count, 3)

    def test_partial_or_untrusted_options(self):
        for bad in ({stage.BINARY: str(self.binary)}, {stage.DIGEST: self.env[stage.DIGEST]},
                    {stage.BINARY: "", stage.DIGEST: ""}, {**self.env, stage.BINARY: "helper"},
                    {**self.env, stage.DIGEST: "f"*64}, {**self.env, stage.DIGEST: "bogus"}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                stage.inputs(bad)
        self.check_clean()

    def test_invalid_elf_even_with_matching_hash(self):
        # Bad magic, class, byte order, ABI, type, CPU, entry point, table bounds,
        # PT_INTERP, PT_DYNAMIC, non-executable load and oversized segment.
        for offset, kind, value in (
            (0, "B", 0), (4, "B", 1), (5, "B", 2), (7, "B", 9), (16, "H", 3),
            (18, "H", 62), (24, "Q", 0), (32, "Q", 4090), (54, "H", 1),
            (56, "H", 0), (120, "I", 3), (120, "I", 2), (68, "I", 4), (96, "Q", 4097),
        ):
            data = fixture_elf()
            struct.pack_into("<" + kind, data, offset, value)
            self.binary.write_bytes(data)
            with self.subTest(offset=offset, value=value), self.assertRaises(ValueError):
                stage.inputs({**self.env, stage.DIGEST: sha256(data).hexdigest()})
        self.check_clean()

    def test_extra_payload_cannot_enter_root(self):
        files = stage.inputs(self.env)
        files[Path("usr/local/bin/identity")] = b"unlisted"
        with self.assertRaises(ValueError), stage.staged(self.root, files):
            self.fail("unexpected staging payload")
        self.check_clean()

    def test_reject_links_unsafe_modes_and_missing_source(self):
        for mode in (0o644, 0o775, 0o757):
            self.binary.chmod(mode)
            with self.assertRaises(ValueError):
                stage.inputs(self.env)
        self.binary.chmod(0o755)
        symlink = self.base / "alias"
        symlink.symlink_to(self.binary)
        with self.assertRaises(ValueError):
            stage.inputs({**self.env, stage.BINARY: str(symlink)})
        source = self.client / "app.py"
        source.chmod(0o666)
        with self.assertRaises(ValueError):
            stage.inputs(self.env)
        source.unlink()
        with self.assertRaises(OSError):
            stage.inputs(self.env)
        source.symlink_to(self.client / "secret")
        with self.assertRaises(ValueError):
            stage.inputs(self.env)
        self.check_clean()

    def test_no_orphans_on_pack_or_copy_failure(self):
        with patch.dict(os.environ, self.env, clear=True):
            with patch.object(stage.subprocess, "call", return_value=7):
                self.assertEqual(stage.main(self.command), 7)
            self.check_clean()
            with patch.object(stage.subprocess, "call", side_effect=OSError):
                with self.assertRaises(OSError):
                    stage.main(self.command)
            self.check_clean()
            with patch.object(stage.os, "fchmod", side_effect=[None, None, OSError]):
                with self.assertRaises(OSError):
                    stage.main(self.command)
            self.check_clean()

    def test_stale_destinations_rejected_even_if_disabled(self):
        for node in (self.lib, self.bin / "akita-iroh", self.bin / "akita-iroh-lan"):
            node.symlink_to(self.base / "missing")
            with self.assertRaises(ValueError), stage.staged(self.root, {}):
                self.fail("packed stale Iroh files")
            self.assertTrue(node.is_symlink())
            node.unlink()
        self.check_clean()

    def test_marker_and_destination_guards(self):
        self.bin.rmdir()
        self.bin.symlink_to(self.client)
        with self.assertRaises(ValueError), stage.staged(self.root, stage.inputs(self.env)):
            self.fail("followed redirect")
        self.assertFalse((self.client / "akita-iroh").exists())
        self.bin.unlink()
        self.bin.mkdir()
        self.marker.unlink()
        with self.assertRaises(ValueError), stage.staged(self.root, {}):
            self.fail("accepted an unmarked tree")


if __name__ == "__main__":
    unittest.main()
