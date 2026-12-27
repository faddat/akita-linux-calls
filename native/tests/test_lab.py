# SPDX-License-Identifier: GPL-2.0-only
"""Exercise launcher constraints without running QEMU or SSH."""
import argparse
import os
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import lab


class LabTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)
        for file in ("Image", "client", "root.sqfs"):
            (self.root / file).write_bytes(b"fixture")
            (self.root / file).chmod(0o600)
        for name in lab.NAMES:
            folder = self.root / name
            folder.mkdir()
            (folder / "initramfs.cpio.lz4").write_bytes(b"fixture")
            (folder / "host.pub").write_text(f"ssh-ed25519 fixture-{name}\n")

    def test_guest_devices_never_include_disks_or_host_audio(self):
        for i in (1, 2):
            argv = lab.command(i, "tcg", portrait=True)
            for flag in ("-drive", "-blockdev", "-audio", "-audiodev", "-hda", "-usbdevice"):
                self.assertNotIn(flag, argv)
            cmd = " ".join(argv)
            self.assertIn("restrict=on", cmd)
            self.assertEqual(cmd.count("hostfwd=tcp:127.0.0.1:"), 2)
            self.assertIn("addr.type=unix,addr.path=calls.sock", cmd)
            self.assertIn(f"akita.peer={i}", cmd)
            self.assertIn("1080,yres=2400", cmd)
            self.assertNotIn("usb-host", cmd)

    def test_wire_is_opt_in_and_only_switches_second_private_client(self):
        self.assertEqual(lab.wire_arguments(self.root, None, None), [])
        self.assertEqual(lab.wire_arguments(self.root, "0", None)[-4:], ["--delay-ms", "0", "--loss-every", "0"])
        self.assertEqual(lab.wire_arguments(self.root, None, "43,37")[-1], "43,37")
        self.assertEqual(lab.command(1, "tcg"), lab.command(1, "tcg", wired=True))
        self.assertEqual([arg.replace("calls.sock", "wire.sock") for arg in lab.command(2, "tcg")],
                         lab.command(2, "tcg", wired=True))

    def test_wire_refuses_stale_entries_and_invalid_settings_before_boot(self):
        for delay, loss in (("5001", None), ("", None), ("45,-1", "2"), (None, "1000001"), (None, "1,2,3")):
            with self.assertRaises(argparse.ArgumentTypeError):
                lab.wire_arguments(self.root, delay, loss)
        for name in ("wire.json", "wire.sock", "wire.off"):
            path = self.root / name
            path.symlink_to("nonexistent")
            with self.assertRaises(ValueError):
                lab.wire_arguments(self.root, None, "0")
            path.unlink()

    def test_no_console_changes_only_the_kernel_console(self):
        serial = lab.command(1, "hvf")
        silent = lab.command(1, "hvf", silent=True)
        index = serial.index("-append") + 1
        self.assertIn("console=null ", silent[index])
        serial[index] = serial[index].replace("console=ttyAMA0", "console=null")
        self.assertEqual(serial, silent)

    def test_private_inputs_and_pinned_keys(self):
        lab.require_private(self.root)
        lab.ssh_config(self.root)
        config = (self.root / "ssh_config").read_text()
        self.assertEqual(config.count("HostKeyAlias akita-"), 4)
        for option in ("StrictHostKeyChecking yes", "ClearAllForwardings yes",
                       "IdentityAgent none", "HostName 127.0.0.1"):
            self.assertIn(option, config)
        for port in range(26251, 26255):
            self.assertIn(f"Port {port}\n", config)

    def test_rejects_loose_permissions(self):
        for path, perms in ((self.root, 0o750), (self.root / "client", 0o644)):
            saved = path.stat().st_mode
            path.chmod(perms)
            with self.assertRaises(ValueError):
                lab.require_private(self.root)
            os.chmod(path, saved)

    def test_rejects_duplicate_host_keys(self):
        (self.root / "two/host.pub").write_bytes((self.root / "one/host.pub").read_bytes())
        with self.assertRaises(ValueError):
            lab.ssh_config(self.root)

    def test_rejects_linked_inputs(self):
        image = self.root / "Image"
        image.unlink()
        image.symlink_to("client")
        with self.assertRaises(ValueError):
            lab.require_private(self.root)
