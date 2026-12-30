# SPDX-License-Identifier: GPL-2.0-only
"""Offline launcher tests. No guest, display, SSH, network or real socket."""

from contextlib import redirect_stderr, redirect_stdout
import io
import os
from pathlib import Path
import signal
import stat
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from compact import preview  # noqa: E402


def values(argv, option):
    return [argv[i + 1] for i, flag in enumerate(argv) if flag == option]


class CompactTests(unittest.TestCase):
    def setUp(self):
        self.temp = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.folder = self.temp / "private bundle"
        self.folder.mkdir(mode=0o700)
        for name in (*preview.INPUTS, "client", "link.sock", "console.log"):
            path = self.folder / name
            path.write_bytes(b"fixture")
            path.chmod(0o600)
        self.output = self.enterContext(redirect_stdout(io.StringIO()))
        self.enterContext(redirect_stderr(io.StringIO()))
        self.popen = self.enterContext(patch.object(preview.subprocess, "Popen"))
        self.pause = self.enterContext(patch.object(preview.time, "sleep"))
        self.cwd = Path.cwd()

    def invoke(self, *options):
        return preview.main([str(self.folder), *options])

    def test_launch_argv_is_diskless_quiet_and_offline(self):
        for system, display in (("darwin", "cocoa"), ("linux", "gtk")):
            with self.subTest(system=system), patch.object(sys, "platform", system):
                argv = preview.command(self.folder, accel="tcg")
                self.assertEqual(argv[0], "qemu-system-aarch64")
                self.assertEqual(values(argv, "-kernel"), [str(self.folder / "Image")])
                self.assertEqual(values(argv, "-initrd"), [str(self.folder / "initramfs.cpio.lz4")])
                self.assertEqual(values(argv, "-machine"), ["virt,accel=tcg"])
                self.assertEqual(values(argv, "-cpu"), ["max"])
                self.assertEqual(values(argv, "-m"), ["1600M"])
                self.assertEqual(values(argv, "-display"), [display + ",zoom-to-fit=on"])
                self.assertEqual(values(argv, "-serial"), ["none"])
                self.assertEqual(values(argv, "-monitor"), ["none"])
                self.assertEqual(values(argv, "-nic"), ["none"])
                self.assertEqual(values(argv, "-object"), ["rng-builtin,id=rng0"])
                self.assertEqual(values(argv, "-device"), [
                    "virtio-rng-pci,rng=rng0", "virtio-gpu-pci,xres=1080,yres=2400,edid=off",
                    "virtio-tablet-pci", "virtio-keyboard-pci",
                ])
                self.assertTrue({"-nodefaults", "-no-user-config", "-no-reboot"}.issubset(argv))
                for forbidden in ("-netdev", "-qmp", "-chardev", "-drive", "-blockdev", "-audio",
                                  "-audiodev", "-vnc", "-spice", "-virtfs", "-fsdev", "-usb"):
                    self.assertNotIn(forbidden, argv)
                for forbidden in ("ssh", "hostfwd", "qmp.sock", "console.log", "client", "usb-host"):
                    self.assertNotIn(forbidden, " ".join(argv))

    def test_pair_has_one_private_nic_per_phone(self):
        for peer, server in ((1, "on"), (2, "off")):
            argv = preview.command(self.folder, peer, pair=True, headless=True, accel="hvf")
            self.assertEqual(values(argv, "-netdev"), [
                f"stream,id=lan,addr.type=unix,addr.path=link.sock,server={server}"])
            self.assertEqual([dev for dev in values(argv, "-device") if "net" in dev],
                             [f"virtio-net-pci,netdev=lan,mac=52:54:00:aa:77:0{peer}"])
            self.assertNotIn("-nic", argv)
            self.assertEqual(values(argv, "-cpu"), ["host"])
            self.assertEqual(values(argv, "-display"), ["none"])
            self.assertEqual(set(values(argv, "-append")[0].split()),
                             {"console=null", "rdinit=/init", "akita.lab=virt", "akita.panel=portrait",
                              f"akita.peer={peer}", "net.ifnames=0", "panic=0"})

    def test_native_acceleration_and_portable_fallback(self):
        for system, arch, can_open, expected in (("darwin", "arm64", False, "hvf"),
                                                ("darwin", "x86_64", True, "tcg"),
                                                ("linux", "aarch64", True, "kvm"),
                                                ("linux", "aarch64", False, "tcg"),
                                                ("linux", "x86_64", True, "tcg")):
            with self.subTest(system=system, arch=arch, kvm=can_open), \
                 patch.object(sys, "platform", system), patch.object(preview.platform, "machine", return_value=arch), \
                 patch.object(os, "access", return_value=can_open):
                self.assertEqual(preview.accelerator(), expected)

    def test_no_launch_for_bad_inputs(self):
        for bad in (Path("relative"), self.folder / ".." / self.folder.name, self.temp / "missing"):
            with self.assertRaises(SystemExit):
                preview.main([str(bad)])
        linked = self.temp / "link"
        linked.symlink_to(self.folder)
        with self.assertRaises(SystemExit):
            preview.main([str(linked)])
        self.folder.chmod(0o755)
        with self.assertRaises(SystemExit):
            self.invoke()
        self.folder.chmod(0o700)
        with patch.object(os, "getuid", return_value=os.getuid() + 1), self.assertRaises(SystemExit):
            self.invoke()
        for name in preview.INPUTS:
            item = self.folder / name
            item.chmod(0o644)
            with self.assertRaises(SystemExit):
                self.invoke()
            item.write_bytes(b"")
            item.chmod(0o600)
            with self.assertRaises(SystemExit):
                self.invoke()
            item.unlink()
            item.symlink_to(self.folder / "client")
            with self.assertRaises(SystemExit):
                self.invoke()
            item.unlink()
            item.write_bytes(b"fixture")
            item.chmod(0o600)
        self.popen.assert_not_called()

    def test_private_pair_waits_for_link_and_reaps_both_on_close(self):
        first, second = Mock(), Mock()
        first.poll.return_value = None
        second.poll.return_value = 0
        self.popen.side_effect = (first, second)

        def check(work, child):
            self.assertIs(child, first)
            self.assertEqual(self.popen.call_count, 1)
            self.assertNotEqual(work, self.folder)
            self.assertEqual(stat.S_IMODE(work.stat().st_mode), 0o700)
            self.assertEqual(list(work.iterdir()), [])
            self.assertEqual(work, self.popen.call_args.kwargs["cwd"])

        with patch.object(preview, "wait_for_link", side_effect=check) as waiting:
            self.assertEqual(self.invoke("--pair"), 0)
        waiting.assert_called_once()
        work = waiting.call_args.args[0]
        self.assertFalse(work.exists())
        self.assertEqual(self.popen.call_count, 2)
        for call in self.popen.call_args_list:
            self.assertEqual(call.kwargs["cwd"], work)
            for io_name in ("stdin", "stdout", "stderr"):
                self.assertEqual(call.kwargs[io_name], subprocess.DEVNULL)
        self.assertEqual(Path.cwd(), self.cwd)
        self.assertTrue(all(f.read_bytes() == b"fixture" for f in self.folder.iterdir()))
        first.terminate.assert_called_once()
        second.terminate.assert_not_called()
        for child in first, second:
            child.wait.assert_called_once()

    def test_socket_wait_observes_readiness_and_failure(self):
        first = Mock()
        first.poll.return_value = None
        info = SimpleNamespace(st_mode=stat.S_IFSOCK | 0o600, st_uid=os.getuid())
        with patch.object(Path, "lstat", side_effect=[FileNotFoundError(), info]):
            preview.wait_for_link(self.temp, first)
        self.pause.assert_called_once()
        with patch.object(Path, "lstat", side_effect=FileNotFoundError()), \
                patch.object(preview.time, "monotonic", side_effect=[1, 20]), self.assertRaises(TimeoutError):
            preview.wait_for_link(self.temp, first)
        with self.assertRaises(RuntimeError):
            preview.wait_for_link(self.folder, first)  # A regular file named link.sock.
        first.poll.return_value = 1
        with self.assertRaises(RuntimeError):
            preview.wait_for_link(self.temp, first)

    def test_pair_launch_failure_reaps_first(self):
        first = Mock()
        first.poll.return_value = None
        self.popen.side_effect = (first, OSError("fixture failure"))
        with patch.object(preview, "wait_for_link"), self.assertRaises(SystemExit):
            self.invoke("--pair", "--headless")
        first.terminate.assert_called_once()
        first.wait.assert_called_once()
        self.assertFalse(self.popen.call_args.kwargs["cwd"].exists())

    def test_interrupted_headless_launch_forces_stuck_child_to_stop(self):
        original = signal.getsignal(signal.SIGTERM)
        proc = self.popen.return_value
        proc.poll.return_value = None
        proc.wait.side_effect = (subprocess.TimeoutExpired("fixture", 5), 0)
        self.pause.side_effect = KeyboardInterrupt
        self.assertEqual(self.invoke("--headless"), 130)
        self.assertIs(signal.getsignal(signal.SIGTERM), original)
        proc.terminate.assert_called_once()
        proc.kill.assert_called_once()
        self.assertEqual(proc.wait.call_count, 2)
        self.assertNotIn("PIN", self.output.getvalue())
        self.assertFalse(self.popen.call_args.kwargs["cwd"].exists())

    def test_guest_failure_is_reported(self):
        self.popen.return_value.poll.return_value = 1
        with self.assertRaisesRegex(SystemExit, "QEMU failed"):
            self.invoke()
        self.popen.return_value.wait.assert_called_once()

    def test_out_of_scope_arguments_rejected(self):
        for flag in ("--ssh", "--qmp", "--hostfwd", "--usb", "--pa"):
            with self.assertRaises(SystemExit):
                self.invoke(flag)
        for kwargs in (dict(peer=2), dict(peer=3, pair=True), dict(accel="bad")):
            with self.assertRaises(ValueError):
                preview.command(self.folder, **kwargs)
        self.popen.assert_not_called()


if __name__ == "__main__":
    unittest.main()
