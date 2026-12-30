# SPDX-License-Identifier: GPL-2.0-only
"""Synthetic owner-candidate checks. No actual signing, unpacker or emulator."""
from contextlib import redirect_stderr, redirect_stdout
from hashlib import sha256
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from compact import check_handoff as h  # noqa: E402


SERIAL = (b"akita-compact: EMBEDDED_VERIFIED\r\nakita-compact: SWITCH_ROOT\r\n"
          b"systemd[1]: systemd 255.5-1 running in system mode.\r\n"
          b"python3[123]: akita-compact: STOP GUARDS\r\n")


class SerialTests(unittest.TestCase):
    def observe(self, data, *, alive=True):
        vm = Mock()
        vm.poll.return_value = None if alive else 0
        now = [0]
        blocks = [data[i:i+13] for i in range(0, len(data), 13)]

        def ready(inputs, _out, _errors, timeout):
            if blocks:
                return inputs, [], []
            now[0] += timeout
            return [], [], []

        with patch.object(h.time, "monotonic", lambda: now[0]), patch.object(h.select, "select", ready), \
                patch.object(h.os, "read", lambda *_: blocks.pop(0)):
            h.observe(vm, 180)
        self.assertEqual(now[0], .5)

    def test_split_serial_and_bounded_grace(self):
        self.observe(SERIAL)

    def test_closed_unknown_out_of_order_or_incomplete_output_fails(self):
        with self.assertRaises(ValueError):
            self.observe(SERIAL, alive=False)
        for data in (b"", SERIAL[:-1], SERIAL.replace(b"255.", b"2550."), SERIAL.replace(b"255.", b"256."),
                     SERIAL.replace(b"STOP GUARDS", b"STOP GUARDS_MORE"),
                     SERIAL.replace(b"SWITCH_ROOT", b"EMBEDDED_VERIFIED"),
                     SERIAL.replace(b"EMBEDDED_VERIFIED", b"SWITCH_ROOT"),
                     b"akita-compact: LAN_READY\n" + SERIAL, b"X"*8193 + SERIAL,
                     SERIAL + b"akita-compact: KEYPAD_READY\n", SERIAL + b"Kernel panic - halted",
                     SERIAL + b"akita-compact: PHOSH_LOCKED_START\n"):
            with self.subTest(length=len(data)), self.assertRaises(ValueError):
                self.observe(data)


class CandidateTests(unittest.TestCase):
    def setUp(self):
        top = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.root = top / "private candidate"
        self.tools = top / "public tools"
        self.tools.mkdir(mode=0o755)
        self.factory = top / "factory.zip"
        self.board, self.owner = self.root / "boot", self.root / "owner"
        for folder in (self.root, self.root / "unsigned", self.board, self.owner):
            folder.mkdir(mode=0o700)
        for path in (self.tools / h.UNPACK, self.tools / "system/external/avb/avbtool.py", self.factory):
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_bytes(b"public fixture")
            path.chmod(0o644)
        for name in ("Image", "zuma-akita.dtb", "initramfs.cpio.lz4"):
            path = self.board / name
            path.write_bytes(name.encode())
            path.chmod(0o600)
        images = {}
        for name in (*h.PARTS, "dtbo"):
            path = self.owner / (name + ".img")
            data = name.encode()
            path.write_bytes(data)
            path.chmod(0o600)
            images[path.name] = {"size": len(data), "sha256": sha256(data).hexdigest()}
        self.index = self.owner / "MANIFEST.json"
        self.index.write_text(json.dumps({"images": images}))
        self.index.chmod(0o600)
        self.args = [str(self.root), "--factory", str(self.factory), "--tools", str(self.tools), "--accel", "tcg"]
        self.log = self.enterContext(redirect_stdout(io.StringIO()))
        self.enterContext(redirect_stderr(self.log))
        self.run_tool = self.enterContext(patch.object(subprocess, "run", side_effect=self.tool))
        self.pin = Mock(return_value=self.tools / h.UNPACK)
        self.enterContext(patch.dict(h.verify.HANDOFF, pin_unpacker=self.pin))
        self.ramdisk = self.enterContext(patch.object(h.verify, "ramdisk"))
        self.observe = self.enterContext(patch.object(h, "observe"))
        self.popen = self.enterContext(patch.object(subprocess, "Popen"))
        self.vm = self.popen.return_value.__enter__.return_value
        self.vm.poll.return_value = None

    def tool(self, argv, *, cwd, stdout, **kwargs):
        if argv[0] == "lz4":
            stdout.write(b"Image")
        elif "--boot_img" in argv:
            part = argv[-1]
            self.assertEqual(argv[4], cwd / (part + ".img"))
            self.assertEqual(argv[4].read_bytes(), part.encode())
            (cwd / part).mkdir()
            if part == "vendor_kernel_boot":
                (cwd / part / "dtb").write_bytes(b"zuma-akita.dtb")
            if part != "boot":
                output = "ramdisk" if part == "init_boot" else "vendor_ramdisk00"
                (cwd / part / output).write_bytes(b"initramfs.cpio.lz4" if part == "vendor_kernel_boot"
                                                   else part.encode())
        return subprocess.CompletedProcess(argv, 0)

    def test_verify_before_unpack_and_use_assembled_payload_only(self):
        def running(*_):
            work = self.popen.call_args.kwargs["cwd"]
            self.assertEqual((work / "initrd").read_bytes(), b"vendor_bootinitramfs.cpio.lz4init_boot")
            self.assertEqual((work / "Image").read_bytes(), b"Image")

        self.observe.side_effect = running
        self.assertEqual(h.main(self.args), 0)
        verify = self.run_tool.call_args_list[0]
        self.assertEqual(verify.args[0], [sys.executable, "-IB", h.verify.BOOT / "owner/prepare.py", "verify",
                                         "--unsigned", self.root / "unsigned", "--tools", self.tools,
                                         "--factory", self.factory])
        self.assertTrue(verify.kwargs["check"])
        self.assertEqual(verify.kwargs["stdout"], subprocess.DEVNULL)
        self.assertEqual(verify.kwargs["stderr"], subprocess.DEVNULL)
        argv, opts = self.popen.call_args.args[0], self.popen.call_args.kwargs
        work = opts["cwd"]
        self.pin.assert_called_once_with(self.tools / h.UNPACK, work)
        self.ramdisk.assert_called_once_with(work, work / "vendor_kernel_boot/vendor_ramdisk00", self.board)
        for flag, value in (("-display", "none"), ("-monitor", "none"), ("-serial", "stdio"),
                            ("-kernel", str(work / "Image")), ("-initrd", "initrd"), ("-nic", "none")):
            self.assertEqual(argv[argv.index(flag)+1], value)
        self.assertIn(h.CONSOLE, argv[argv.index("-append")+1])
        self.assertTrue(set(argv).isdisjoint({"-drive", "-netdev", "-qmp", "-virtfs", "-usb", "-dtb"}))
        self.assertEqual((opts["stdin"], opts["stdout"], opts["stderr"]),
                         (subprocess.DEVNULL, subprocess.PIPE, subprocess.DEVNULL))
        self.assertNotIn(str(self.root), self.log.getvalue())
        self.vm.terminate.assert_called_once()
        self.assertFalse(work.exists())

    def test_refuse_failed_verification_and_redact_failure(self):
        self.run_tool.side_effect = RuntimeError("private data")
        self.assertEqual(h.main(self.args), 1)
        self.pin.assert_not_called()
        self.popen.assert_not_called()
        self.assertEqual(self.log.getvalue(), "Compact Akita handoff failed.\n")

    def test_refuse_index_replaced_while_verifying(self):
        def replace(*args, **kwargs):
            copy = self.index.with_name("replacement")
            copy.write_bytes(self.index.read_bytes())
            copy.replace(self.index)

        self.run_tool.side_effect = replace
        self.assertEqual(h.main(self.args), 1)
        self.run_tool.assert_called_once()
        self.pin.assert_not_called()
        self.popen.assert_not_called()

    def test_refuse_symlinked_inputs_and_hide_invalid_arguments(self):
        link = self.root.parent / "link"
        link.symlink_to(self.root)
        self.assertEqual(h.main([str(link), *self.args[1:]]), 1)
        board = self.board / "Image"
        board.rename(self.root / "real")
        board.symlink_to(self.root / "real")
        self.assertEqual(h.main(self.args), 1)
        with self.assertRaises(SystemExit):
            h.main([*self.args, "--private-option", str(self.root)])
        self.assertNotIn("private", self.log.getvalue())
        self.run_tool.assert_not_called()
        self.popen.assert_not_called()

    def test_refuse_unsafe_paths_tampered_signed_bytes_and_board_mismatch(self):
        self.tools.chmod(0o775)
        self.assertEqual(h.main(self.args), 1)
        self.run_tool.assert_not_called()
        self.tools.chmod(0o755)
        self.factory.chmod(0o666)
        self.assertEqual(h.main(self.args), 1)
        self.factory.chmod(0o644)
        self.root.chmod(0o755)
        self.assertEqual(h.main(self.args), 1)
        self.root.chmod(0o700)
        self.run_tool.assert_not_called()
        (self.owner / "boot.img").write_bytes(b"fake")
        self.assertEqual(h.main(self.args), 1)
        (self.owner / "boot.img").write_bytes(b"boot")
        (self.board / "zuma-akita.dtb").write_bytes(b"wrong")
        self.assertEqual(h.main(self.args), 1)
        self.popen.assert_not_called()

    def test_interrupted_guest_is_stopped_and_cleaned(self):
        self.observe.side_effect = KeyboardInterrupt
        self.assertEqual(h.main(self.args), 1)
        self.vm.terminate.assert_called_once()
        self.assertFalse(self.popen.call_args.kwargs["cwd"].exists())
