# SPDX-License-Identifier: GPL-2.0-only
"""Host-side fixtures only. No kernel, network, guest or emulator required."""

from contextlib import redirect_stderr, redirect_stdout
from hashlib import sha256
import importlib.util
import io
from pathlib import Path
import stat
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch


HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("peer_vm_run", HERE / "run.py")
lab = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lab)
IMAGE = bytes(56) + b"ARM\x64" + bytes(4)
CPIO = b"070701" + bytes(506)
SUCCESS = b"PL: isolated\r\nPL: kernel\r\nPL: voice\r\nPL: complete\r\n"


class Console(unittest.TestCase):
    def feed(self, data, *, mode="voice", width=8192, status=0, ready=True):
        vm = Mock()
        vm.wait.return_value = status
        stream = io.BytesIO(data)
        with (
            patch.object(lab.os, "read", side_effect=lambda fd, size: stream.read(min(width, size))),
            patch.object(lab.select, "select", return_value=([vm.stdout] if ready else [], [], [])),
        ):
            lab.observe(vm, mode)

    def test_only_expected_markers_in_order_and_clean_shutdown(self):
        for mode in lab.RESULTS:
            data = b"unrelated guest output\n" + SUCCESS.replace(b"voice", mode.encode())
            self.feed(data, mode=mode, width=1)
        for data in (
            b"", SUCCESS[:-2], SUCCESS + b"PL:", SUCCESS + SUCCESS,
            SUCCESS.replace(b"kernel", b"other"), SUCCESS.replace(b"voice", b"handover"),
            SUCCESS.replace(b"PL: kernel\r\n", b""), SUCCESS + b"Oops: panic",
            b"Kernel panic" + SUCCESS, b"x" * 8193 + b"\n" + SUCCESS,
            b"noise\n" * 180000 + SUCCESS,
        ):
            with self.subTest(size=len(data)), self.assertRaises(ValueError):
                self.feed(data)
        with self.assertRaises(ValueError):
            self.feed(SUCCESS, status=1)
        with self.assertRaises(ValueError):
            self.feed(SUCCESS, ready=False)

    def test_guest_refusal_is_reduced_to_fixed_stage(self):
        with self.assertRaises(lab.GuestRefused) as result:
            self.feed(b"private fixture\nPL: isolated\nPL: refused\n", width=3)
        self.assertEqual(result.exception.stage, "kernel setup")


class Runner(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.bundle, self.work = self.root / "bundle", self.root / "work"
        self.bundle.mkdir(mode=0o700)
        self.work.mkdir(mode=0o700)
        self.fixture()
        self.launch = self.enterContext(patch.object(lab.subprocess, "Popen"))
        self.stop = self.enterContext(patch.object(lab.sim.preview, "stop"))
        self.observe = self.enterContext(patch.object(lab, "observe"))
        self.enterContext(patch.object(lab.sim.preview, "accelerator", return_value="hvf"))

    def fixture(self, image=IMAGE, cpio=CPIO):
        files = {"Image": image, "runtime.cpio": cpio}
        files["SHA256SUMS"] = "".join(
            f"{sha256(data).hexdigest()}  {name}\n" for name, data in files.items()
        ).encode()
        for name, data in files.items():
            path = self.bundle / name
            path.write_bytes(data)
            path.chmod(0o600)

    def test_overlay_is_unmodified_sources_on_private_copy(self):
        lab.stage(self.bundle, self.work)
        self.assertEqual((self.bundle / "runtime.cpio").read_bytes(), CPIO)
        data = (self.work / "runtime.cpio").read_bytes()
        self.assertTrue(data.startswith(CPIO + b"070701"))
        self.assertEqual(len(data) % 512, 0)
        self.assertIn((HERE / "init").read_bytes(), data)
        for source in lab.SOURCES:
            self.assertIn(b"opt/repo/" + source.encode() + b"\0", data)
            self.assertIn((lab.REPO / source).read_bytes(), data)

    def test_refuse_bad_inputs_before_launch(self):
        def refuse(bundle):
            with self.assertRaises((OSError, ValueError)):
                lab.run(bundle, "tcg", "voice")
            self.launch.assert_not_called()

        refuse(Path("relative"))
        alias = self.root / "alias"
        alias.symlink_to(self.bundle, target_is_directory=True)
        refuse(alias)
        self.bundle.chmod(0o755)
        refuse(self.bundle)
        self.bundle.chmod(0o700)
        extra = self.bundle / "extra"
        extra.touch()
        refuse(self.bundle)
        extra.unlink()
        image = self.bundle / "Image"
        image.chmod(0o644)
        refuse(self.bundle)
        self.fixture()
        image.write_bytes(IMAGE + b"changed")
        refuse(self.bundle)
        for image, archive in ((bytes(64), CPIO), (IMAGE, bytes(512)), (IMAGE, CPIO + b"x")):
            self.fixture(image, archive)
            refuse(self.bundle)

    def test_fixed_hardware_and_command_line(self):
        init = (HERE / "init").read_text()
        for mode in lab.RESULTS:
            for accel in ("hvf", "kvm", "tcg"):
                argv = lab.command(accel, mode)
                self.assertEqual(argv[:-1], (
                    "qemu-system-aarch64 -no-user-config -nodefaults -no-reboot "
                    f"-machine virt,accel={accel} -cpu {'max' if accel == 'tcg' else 'host'} "
                    "-m 768M -smp 3 -nic none -display none -monitor none -serial stdio "
                    "-object rng-builtin,id=rng0 -device virtio-rng-pci,rng=rng0 "
                    "-kernel Image -initrd runtime.cpio -append"
                ).split())
                self.assertIn(f"mm.peer={mode} ", argv[-1])
                self.assertIn("'" + argv[-1] + "')", init)
        self.assertIn("--reuid=1000 --regid=1000 --clear-groups --no-new-privs", init)
        with self.assertRaises(ValueError):
            lab.command("hvf,usb=on", "voice")

    def test_mode_selection_private_workdir_and_cleanup(self):
        for mode in lab.RESULTS:
            args = [] if mode == "voice" else ["--" + mode]
            with redirect_stdout(io.StringIO()) as out:
                self.assertEqual(lab.main([str(self.bundle), *args]), 0)
            self.assertEqual(out.getvalue(), "PASS. Offline QEMU peer lab. " + lab.RESULTS[mode] + "\n")
            self.assertEqual(self.launch.call_args.args[0], lab.command("hvf", mode))
            options = self.launch.call_args.kwargs
            self.assertEqual(set(options["env"]), {"PATH", "HOME", "TMPDIR"})
            self.assertEqual(options["env"]["HOME"], str(options["cwd"]))
            self.assertIs(options["stdin"], subprocess.DEVNULL)
            self.assertIs(options["stderr"], subprocess.DEVNULL)
            self.assertFalse(options["cwd"].exists())
            self.observe.assert_called_with(self.launch.return_value.__enter__.return_value, mode)
        self.assertEqual(self.stop.call_count, 3)

    def test_errors_and_interruption_are_redacted(self):
        def fail(vm, mode):
            work = self.launch.call_args.kwargs["cwd"]
            self.assertEqual(stat.S_IMODE(work.stat().st_mode), 0o700)
            raise KeyboardInterrupt("private fixture")

        self.observe.side_effect = fail
        with redirect_stderr(io.StringIO()) as err:
            self.assertEqual(lab.main([str(self.bundle)]), 1)
        self.assertNotIn("private fixture", err.getvalue())
        self.assertFalse(self.launch.call_args.kwargs["cwd"].exists())
        self.stop.assert_called_once()
        for args in (["--handover", "--voice-handover"], ["--voice"], ["--accel", "private"]):
            with redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit):
                lab.main([str(self.bundle), *args])
            self.assertEqual(err.getvalue(), "FAIL. Invalid peer lab arguments.\n")
        self.launch.assert_called_once()


if __name__ == "__main__":
    unittest.main()
