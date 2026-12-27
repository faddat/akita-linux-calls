# SPDX-License-Identifier: GPL-2.0-only
"""Offline tests for the single-VM packaged handoff. No keys, network or VM needed."""

import importlib.util
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

NATIVE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(NATIVE))
spec = importlib.util.spec_from_file_location("packaged_handoff", NATIVE / "test-handoff.py")
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)

REPORT = (b"7.3-test\nsystemd 255 (fixture)\n[0.1] Freeing initrd memory: 3332K\n"
          b"[0.2] Warning: unable to open an initial console.\n")


class HandoffTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.work = Path(scratch.name)
        self.board = self.work / "board"
        for name, data in (
            ("boot/kernel", b"kernel"), ("vendor_boot/vendor_ramdisk00", b"A"),
            ("vendor_kernel_boot/vendor_ramdisk00", b"B"), ("init_boot/ramdisk", b"C"),
            ("vendor_kernel_boot/dtb", b"dtb"), ("board/zuma-akita.dtb", b"dtb"),
            ("board/initramfs.cpio.lz4", b"B"), ("board/Image", b"kernel"),
        ):
            path = self.work / name
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(data)

    @staticmethod
    def decompress(work, argv, stage, stdout):
        stdout.write((work / argv[-1]).read_bytes())

    def test_boot_extracted_bytes_without_page_padding(self):
        with patch.object(runner, "checked", self.decompress):
            runner.assemble(self.work, self.board)
        self.assertEqual((self.work / "initrd").read_bytes(), b"ABC")
        self.assertEqual((self.work / "Image").read_bytes(), b"kernel")
        self.assertFalse((self.work / "Image").samefile(self.board / "Image"))

    def test_reject_mismatched_components(self):
        for component in ("boot/kernel", "vendor_kernel_boot/dtb", "vendor_kernel_boot/vendor_ramdisk00"):
            source = self.work / component
            original = source.read_bytes()
            source.write_bytes(b"X" * len(original))
            with self.subTest(component=component), patch.object(runner, "checked", self.decompress):
                with self.assertRaisesRegex(ValueError, "differs from board"):
                    runner.assemble(self.work, self.board)
                self.assertFalse((self.work / "initrd").exists())
            (self.work / "Image").unlink()
            source.write_bytes(original)

    def test_reject_unpinned_unpacker(self):
        bad = self.work / "fake.py"
        bad.write_text("raise AssertionError()")
        with self.assertRaisesRegex(ValueError, "toolchain.lock"):
            runner.pin_unpacker(bad, self.work)
        self.assertFalse((self.work / "unpack_bootimg.py").exists())

    def test_isolated_virt(self):
        argv = runner.command("hvf")
        for flag in ("-dtb", "-drive", "-blockdev", "-hda", "-usb", "-usbdevice", "-qmp"):
            self.assertNotIn(flag, argv)
        self.assertEqual(argv[argv.index("-kernel")+1], "Image")
        self.assertEqual(argv[argv.index("-initrd")+1], "initrd")
        cmd = " ".join(argv)
        self.assertNotIn("usb-host", cmd)
        self.assertIn("console=null rdinit=/init akita.lab=virt akita.peer=1 net.ifnames=0", cmd)
        self.assertEqual(cmd.count("hostfwd="), 2)
        self.assertIn("restrict=on,ipv6=off,hostfwd=tcp:127.0.0.1:26371-:2222,"
                      "hostfwd=tcp:127.0.0.1:26372-:2223", cmd)
        self.assertIn("hubport,id=lan", cmd)
        self.assertIn("mac=52:54:00:aa:77:01", cmd)

    def test_pinned_ssh_both_stages(self):
        for port in (runner.EARLY, runner.POST):
            with patch.object(subprocess, "run") as run:
                runner.ssh(self.work, port, "uname")
            argv = run.call_args.args[0]
            self.assertEqual(run.call_args.kwargs["cwd"], self.work)
            self.assertEqual(argv[:7], ["ssh", "-F", "/dev/null", "-p", str(port), "-i", "./client"])
            for field in ("StrictHostKeyChecking=yes", "UpdateHostKeys=no", "IdentityAgent=none",
                          "IdentitiesOnly=yes", "ClearAllForwardings=yes", "GlobalKnownHostsFile=/dev/null",
                          "UserKnownHostsFile=./known_hosts", "PreferredAuthentications=publickey",
                          "HostKeyAlias=akita-handoff", "root@127.0.0.1"):
                self.assertIn(field, argv)

    def test_fail_closed_on_wrong_receiver(self):
        with patch.object(runner, "wait_ssh", return_value=Mock(returncode=0)), patch.object(runner, "ssh") as ssh:
            with self.assertRaisesRegex(RuntimeError, "non-loader"):
                runner.exercise(None, self.work, self.board, {}, 1)
            ssh.assert_not_called()

    def test_require_kernel_version_console_failure_and_clean_unpack(self):
        self.assertIn("systemd 255", runner.check_boot(REPORT, "7.3-test", 0))
        for output, serial in (
            (REPORT, 1), (REPORT.replace(b"7.3-test", b"other"), 0),
            (REPORT.replace(b"initial console", b"tty"), 0),
            (REPORT.replace(b"Freeing initrd", b"missing"), 0),
            (REPORT + b"Initramfs unpacking failed: Decoding failed", 0),
        ):
            with self.assertRaises(RuntimeError):
                runner.check_boot(output, "7.3-test", serial)

    def test_guest_stopped_after_probe_failure(self):
        with patch.object(runner.socket, "socket"), patch.object(subprocess, "Popen") as popen, \
                patch.object(runner, "exercise", side_effect=RuntimeError("probe failed")):
            vm = popen.return_value.__enter__.return_value
            vm.poll.return_value = None
            vm.wait.side_effect = [subprocess.TimeoutExpired("qemu", 8), 0]
            with self.assertRaisesRegex(RuntimeError, "probe failed"):
                runner.boot(self.work, self.board, {}, "hvf")
            vm.terminate.assert_called_once()
            vm.kill.assert_called_once()
            self.assertEqual(vm.wait.call_count, 2)
