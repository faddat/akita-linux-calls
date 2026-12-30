# SPDX-License-Identifier: GPL-2.0-only
"""Disposable bundles and simulated guest processes only. No QEMU, sockets or real keys."""
from contextlib import ExitStack, redirect_stderr, redirect_stdout
import errno
import io
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from apps import preview


def snapshot(root):
    return {p.relative_to(root): (p.stat().st_mode, p.stat().st_ino, p.stat().st_nlink, p.read_bytes())
            for p in root.rglob("*") if p.is_file()}


class PreviewTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        parent = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.bundle = parent / "source bundle"
        self.bundle.mkdir(mode=0o700)
        for f in ("Image", "root.sqfs", "client", "ssh_config", "known_hosts", "calls.sock", "unrelated"):
            (self.bundle / f).write_text("original " + f)
        (self.bundle / "client").chmod(0o600)
        for name in ("one", "two"):
            directory = self.bundle / name
            directory.mkdir(mode=0o700)
            (directory / "host.pub").write_text(f"ssh-ed25519 fixture-{name}")
            for f in ("initramfs.cpio.lz4", "qmp.sock", "console.log", "qemu.log"):
                (directory / f).write_text(f"original {name} {f}")
        self.output = stack.enter_context(redirect_stdout(io.StringIO()))
        self.terminal = stack.enter_context(patch.object(preview.sys, "stdin"))
        self.terminal.isatty.return_value = True
        self.prompt = stack.enter_context(patch.object(preview.seat, "prompt", return_value=b"12345678\n"))
        self.random = stack.enter_context(patch.object(preview.secrets, "randbelow", return_value=987654321))
        self.popen = stack.enter_context(patch.object(preview.subprocess, "Popen", side_effect=self.spawn))
        self.wait = stack.enter_context(patch.object(preview.lab, "wait_until"))
        self.load = stack.enter_context(patch.object(preview.lab, "load"))
        self.ssh = stack.enter_context(patch.object(preview.lab, "ssh", side_effect=self.respond))
        self.procs = []
        self.linked = True
        self.shutdown_status = 0
        self.shutdown_log = b"reboot: Power down"

    def invoke(self, *flags):
        before = snapshot(self.bundle)
        previous = Path.cwd()
        try:
            return preview.main([str(self.bundle), *flags])
        finally:
            self.assertEqual(previous, Path.cwd())
            self.assertEqual(before, snapshot(self.bundle))
            self.assertFalse(list(self.bundle.parent.glob(".akita-preview-*")))
            for pin in ("12345678", "0987654321"):
                self.assertNotIn(pin, self.output.getvalue() + repr(self.popen.call_args_list))

    def spawn(self, argv, **kwargs):
        work = Path.cwd()
        self.assertNotEqual(work, self.bundle)
        self.assertEqual(stat.S_IMODE(work.stat().st_mode), 0o700)
        self.assertNotIn("original", Path("ssh_config").read_text())
        self.assertIn("StrictHostKeyChecking yes", Path("ssh_config").read_text())
        for f in ("client", "one/initramfs.cpio.lz4", "two/host.pub"):
            self.assertFalse(Path(f).samefile(self.bundle / f))
            self.assertEqual(stat.S_IMODE(Path(f).stat().st_mode), 0o600)
        for f in ("Image", "root.sqfs"):
            self.assertEqual(Path(f).samefile(self.bundle / f), self.linked)
            self.assertEqual(Path(f).read_bytes(), (self.bundle / f).read_bytes())
        for f in ("unrelated", "one/qmp.sock", "calls.sock", "one/console.log"):
            self.assertFalse(Path(f).exists())
        self.assertEqual(kwargs["stdin"], subprocess.DEVNULL)
        self.assertEqual(argv[argv.index("-audiodev") + 1], "none,id=quiet")
        self.assertIn("virtio-sound-pci,audiodev=quiet", argv)
        self.assertIn("virtio-gpu-pci,xres=1080,yres=2400,edid=off", argv)
        self.assertIn("akita.panel=portrait", argv[argv.index("-append") + 1])
        self.assertNotRegex(" ".join(argv), r"usb-host|bridge|tap,|-drive|-blockdev|-virtfs|/dev/(disk|sd)")
        self.assertEqual(argv.count("-netdev"), 2)
        guest = len(self.procs) + 1
        base = 26250 + 2 * guest
        self.assertIn("user,id=ctl,restrict=on,ipv6=off,"
                      f"hostfwd=tcp:127.0.0.1:{base-1}-:2222,hostfwd=tcp:127.0.0.1:{base}-:2223", argv)
        proc = Mock()
        proc.poll.return_value = None
        proc.wait.return_value = 0
        self.procs.append(proc)
        return proc

    def respond(self, name, command, *, input, timeout):
        self.assertNotIn("12345678", repr(command))
        self.assertNotIn("0987654321", repr(command))
        if command == [preview.seat.VIRTUAL]:
            if input == b"12345678\n":
                self.procs[0].poll.return_value = 0  # close first window
            return subprocess.CompletedProcess([], 0, b"AKITA_PHOSH_STARTED\n", b"")
        self.assertEqual(input, b"")
        self.assertIn("virt eth0 10.0.2.15", command[0])
        if command == [preview.POWER_OFF]:
            self.procs[preview.lab.NAMES.index(name)].poll.return_value = 0
            Path(name, "console.log").write_bytes(self.shutdown_log)
            return subprocess.CompletedProcess([], self.shutdown_status)
        self.assertEqual(command, [preview.CHECK])
        return subprocess.CompletedProcess([], 0)

    def test_default_single_gui(self):
        self.assertEqual(self.invoke(), 0)
        self.popen.assert_called_once()
        argv = self.popen.call_args.args[0]
        self.assertIn(argv[argv.index("-display") + 1], ("gtk", "cocoa"))
        self.assertIn("hubport,id=lan,hubid=7", argv)
        self.assertNotIn("calls.sock", " ".join(argv))
        self.wait.assert_not_called()
        self.prompt.assert_called_once()
        self.random.assert_not_called()
        self.assertEqual(self.ssh.call_args.args, ("one", [preview.seat.VIRTUAL]))
        self.assertEqual(self.ssh.call_args.kwargs["input"], b"12345678\n")
        self.assertEqual(self.load.call_args.args[0], "one")

    def test_headless_pair_uses_separate_inputs_and_powers_down(self):
        self.terminal.isatty.return_value = False
        for f in ("Image", "root.sqfs", "client", "client.pub"):
            path = self.bundle / "two" / f
            path.write_text("second " + f)
            path.chmod(0o600)
        self.shutdown_status = 255
        self.assertEqual(self.invoke("--pair", "--headless", "--accel", "tcg"), 0)
        self.wait.assert_called_once()
        self.assertEqual(self.popen.call_count, 2)
        for call, role, image in zip(self.popen.call_args_list, ("on", "off"), ("Image", "two/Image")):
            argv = call.args[0]
            self.assertIn(f"stream,id=lan,addr.type=unix,addr.path=calls.sock,server={role}", argv)
            self.assertIn("virt,accel=tcg", argv)
            self.assertEqual(argv[argv.index("-kernel") + 1], image)
            self.assertEqual(argv[argv.index("-display") + 1], "none")
        self.assertEqual([c.args[0] for c in self.load.call_args_list], ["one", "two"])
        self.prompt.assert_not_called()
        self.assertEqual(self.random.call_count, 2)
        self.assertEqual([c.kwargs["input"] for c in self.ssh.call_args_list if c.args[1] == [preview.seat.VIRTUAL]],
                         [b"0987654321\n"] * 2)
        self.assertEqual([c.args[0] for c in self.ssh.call_args_list if c.args[1] == [preview.POWER_OFF]],
                         ["two", "one"])
        for proc in self.procs:
            proc.terminate.assert_not_called()

    def test_copy_fallback(self):
        self.linked = False
        with patch.object(preview.os, "link", side_effect=OSError(errno.EXDEV, "fixture")):
            self.assertEqual(self.invoke("--headless"), 0)

    def test_read_only_volume_uses_private_temporary_copy(self):
        self.linked = False
        temporary = tempfile.TemporaryDirectory
        fallback = self.bundle.parent / "fallback"
        fallback.mkdir()

        def create(*, prefix, dir):
            if dir == self.bundle.parent:
                raise OSError(errno.EROFS, "fixture")
            self.assertEqual(dir, fallback)
            return temporary(prefix=prefix, dir=dir)

        with patch.object(tempfile, "TemporaryDirectory", side_effect=create), \
                patch.object(tempfile, "gettempdir", return_value=str(fallback)), \
                patch.object(preview.os, "link", side_effect=OSError(errno.EROFS, "fixture")):
            self.assertEqual(self.invoke("--headless"), 0)
            self.assertFalse(list(fallback.iterdir()))
            with patch.object(tempfile, "gettempdir", return_value=str(self.bundle / "one")):
                with self.assertRaisesRegex(SystemExit, "outside"):
                    self.invoke("--headless")

    def test_rejects_unsafe_bundle_before_start(self):
        self.bundle.chmod(0o755)
        with self.assertRaises(SystemExit):
            self.invoke("--headless")
        self.bundle.chmod(0o700)
        (self.bundle / "Image").unlink()
        (self.bundle / "Image").symlink_to("root.sqfs")
        with self.assertRaises(SystemExit):
            self.invoke("--headless")
        self.popen.assert_not_called()

    def test_no_pin_from_pipe(self):
        self.terminal.isatty.return_value = False
        with self.assertRaisesRegex(SystemExit, "interactive"):
            self.invoke()
        self.prompt.assert_not_called()
        self.popen.assert_not_called()

    def test_chat_requires_both_flags_before_launch(self):
        for flags in ((), ("--pair",), ("--headless",)):
            with self.subTest(flags=flags), redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit):
                self.invoke("--check-chat", *flags)
            self.assertIn("requires --pair --headless", err.getvalue())
        self.popen.assert_not_called()

    def test_silent_calls_requires_separate_pair(self):
        for flags in ((), ("--headless",), ("--pair", "--copy-invite"), ("--host-chat",),
                      ("--pair", "--headless", "--check-chat")):
            with self.subTest(flags=flags), redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit):
                self.invoke("--silent-calls", "/helper", "0" * 64, *flags)
            self.assertIn("--silent-calls requires --pair", err.getvalue())
        self.popen.assert_not_called()

    def test_silent_calls_refuse_helper_before_qemu(self):
        with self.assertRaisesRegex(SystemExit, "AKITA_CHAT_SHA256"):
            self.invoke("--pair", "--silent-calls", "/helper", "wrong")
        self.popen.assert_not_called()

    def test_silent_calls_installed_after_load_before_first_pin(self):
        def install(ssh, name, bundle):
            self.assertIs(self.ssh, ssh)
            self.assertEqual(self.load.call_count, 2)
            self.ssh.assert_not_called()
            self.prompt.assert_not_called()
            self.assertEqual(bundle, "temporary")

        with patch("apps.silent.prepare", return_value="temporary") as prepare, \
                patch("apps.silent.install", side_effect=install) as add, \
                patch("apps.silent_check.run") as check:
            self.assertEqual(self.invoke("--pair", "--silent-calls", "/helper", "0" * 64), 0)
            prepare.assert_called_once_with("/helper", "0" * 64)
            self.assertEqual([c.args[1] for c in add.call_args_list], ["one", "two"])
            self.assertEqual(self.prompt.call_count, 2)
            check.assert_not_called()
        self.assertIn("Open Call Preview", self.output.getvalue())

    def test_silent_call_check_after_both_seats_reaps_guests_on_error(self):
        def fail():
            self.assertEqual([c.args[0] for c in self.ssh.call_args_list if c.args[1] == [preview.CHECK]],
                             ["one", "two"])
            raise RuntimeError("synthetic call failed")

        with patch("apps.silent.prepare"), patch("apps.silent.install"), \
                patch("apps.silent_check.run", side_effect=fail), self.assertRaisesRegex(SystemExit, "synthetic call"):
            self.invoke("--pair", "--headless", "--silent-calls", "/helper", "0" * 64)
        self.assertEqual([c.args[0] for c in self.ssh.call_args_list if c.args[1] == [preview.POWER_OFF]],
                         ["two", "one"])
        self.prompt.assert_not_called()

    def test_silent_install_failure_never_prompts(self):
        with patch("apps.silent.prepare"), patch("apps.silent.install", side_effect=RuntimeError("install failed")), \
                self.assertRaisesRegex(SystemExit, "install failed"):
            self.invoke("--pair", "--silent-calls", "/helper", "0" * 64)
        self.prompt.assert_not_called()
        for proc in self.procs:
            proc.terminate.assert_called_once()

    def test_invite_requires_interactive_pair(self):
        for flags in ((), ("--headless",), ("--pair", "--headless"), ("--pair", "--headless", "--check-chat")):
            with self.subTest(flags=flags), redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit):
                self.invoke("--copy-invite", *flags)
            self.assertIn("requires --pair without --headless", err.getvalue())
        self.popen.assert_not_called()

    def test_host_chat_requires_one_interactive_seat(self):
        for flags in (("--pair",), ("--headless",), ("--pair", "--headless"),
                      ("--pair", "--copy-invite"), ("--pair", "--headless", "--check-chat")):
            with self.subTest(flags=flags), redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit):
                self.invoke("--host-chat", *flags)
            self.assertIn("requires a single interactive phone", err.getvalue())
        self.popen.assert_not_called()

    def test_host_chat_only_after_explicit_request_and_seat(self):
        def offer(ssh, procs):
            self.assertIs(ssh, self.ssh)
            self.assertEqual(list(procs), self.procs)
            self.prompt.assert_called_once()
            self.assertEqual([c.args for c in ssh.call_args_list], [("one", [preview.seat.VIRTUAL])])
            self.assertTrue(Path("ssh_config").is_file())

        with patch("apps.host_chat.prompt", side_effect=offer) as prompt:
            self.assertEqual(self.invoke("--host-chat"), 0)
            prompt.assert_called_once()
        self.assertEqual(self.ssh.call_count, 1)

    def test_offer_invite_only_after_both_private_seats(self):
        def offer(ssh, procs):
            self.assertIs(ssh, self.ssh)
            self.assertEqual(list(procs), self.procs)
            self.assertEqual(self.prompt.call_count, 2)
            self.assertEqual([c.args for c in ssh.call_args_list],
                             [(name, [preview.seat.VIRTUAL]) for name in ("one", "two")])
            self.assertTrue(Path("ssh_config").is_file())

        with patch("apps.copy_invite.prompt", side_effect=offer) as prompt:
            self.assertEqual(self.invoke("--pair", "--copy-invite"), 0)
            prompt.assert_called_once()
        self.assertEqual(self.ssh.call_count, 2)

    def test_chat_runs_after_both_seats_and_shuts_down_even_on_failure(self):
        def failed_check():
            self.assertEqual([c.args for c in self.ssh.call_args_list], [
                ("one", [preview.seat.VIRTUAL]), ("one", [preview.CHECK]),
                ("two", [preview.seat.VIRTUAL]), ("two", [preview.CHECK]),
            ])
            self.assertTrue(Path("ssh_config").is_file())
            raise RuntimeError("test chat failure")

        with patch("apps.chat_check.run", side_effect=failed_check), self.assertRaisesRegex(SystemExit, "test chat"):
            self.invoke("--check-chat", "--pair", "--headless")
        self.assertEqual([c.args[0] for c in self.ssh.call_args_list if c.args[1] == [preview.POWER_OFF]],
                         ["two", "one"])
        for proc in self.procs:
            proc.terminate.assert_not_called()

    def test_interrupted_pair_reaps_only_its_children(self):
        self.wait.side_effect = KeyboardInterrupt
        self.assertEqual(self.invoke("--pair"), 130)
        self.popen.assert_called_once()
        self.procs[0].terminate.assert_called_once()
        self.procs[0].wait.assert_called_once()
        self.load.assert_not_called()

    def test_failed_loader_stops_before_pin_and_redacts_guest_errors(self):
        self.load.side_effect = RuntimeError("sensitive diagnostic")
        with self.assertRaises(SystemExit) as error:
            self.invoke("--pair")
        self.assertNotIn("sensitive", str(error.exception) + self.output.getvalue())
        self.prompt.assert_not_called()
        self.ssh.assert_not_called()
        for proc in self.procs:
            proc.terminate.assert_called_once()

    def test_failed_phosh_stops_without_echoing_output(self):
        self.ssh.side_effect = [subprocess.CompletedProcess([], 0, b"other output", b"0987654321")]
        with self.assertRaisesRegex(SystemExit, "Phosh") as error:
            self.invoke("--headless")
        self.assertNotIn("0987654321", str(error.exception))
        self.procs[0].terminate.assert_called_once()

    def test_disconnection_alone_does_not_prove_shutdown(self):
        self.shutdown_status = 255
        self.shutdown_log = b"unrelated"
        with self.assertRaisesRegex(SystemExit, "shutdown"):
            self.invoke("--headless")


if __name__ == "__main__":
    unittest.main()
