# SPDX-License-Identifier: GPL-2.0-only
"""Exercise launcher constraints without running QEMU or SSH."""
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
