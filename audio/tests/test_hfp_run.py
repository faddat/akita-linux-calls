# SPDX-License-Identifier: GPL-2.0-only
"""Host-side headset runner with synthetic files, serial data and a mock VM."""

from contextlib import redirect_stderr, redirect_stdout
from hashlib import sha256
import importlib.util
import io
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, Mock, call, patch


spec = importlib.util.spec_from_file_location(
    "headset_run", Path(__file__).resolve().parents[1] / "headset-lab/run.py"
)
lab = importlib.util.module_from_spec(spec)
with patch.object(sys, "path", sys.path.copy()):
    spec.loader.exec_module(lab)

STEPS = (
    b"isolated kernel controllers powered paired connected iroh-connected iroh-active "
    b"iroh-duplex iroh-muted iroh-resumed iroh-text iroh-return iroh-ended streams complete"
).split()
LINES = [b"HF: " + step + b"\r\n" for step in STEPS]
SUCCESS = b"".join(LINES)
IMAGE = bytes(56) + b"ARM\x64" + bytes(4)


class Serial(unittest.TestCase):
    def observe(self, data, *, width=8192, code=None, clock=None):
        stream = io.BytesIO(data)
        vm = Mock()
        vm.wait.return_value = vm.poll.return_value = code
        waits = []

        def ready(reads, writes, errors, timeout):
            self.assertEqual((reads, writes, errors), ([vm.stdout], [], []))
            waits.append(timeout)
            live = stream.tell() < len(data) or code is not None
            return reads if live else [], [], []

        def read(fd, n):
            self.assertEqual(fd, vm.stdout.fileno.return_value)
            return stream.read(min(width, n))

        output = io.StringIO()
        with (
            patch.multiple(
                lab,
                os=SimpleNamespace(read=read),
                select=SimpleNamespace(select=ready),
                time=SimpleNamespace(monotonic=clock or (lambda: 1)),
            ),
            redirect_stdout(output),
            redirect_stderr(output),
        ):
            lab.observe(vm)
        self.assertEqual(output.getvalue(), "")
        return waits

    def test_complete_even_with_split_crlf_and_hidden_guest_noise(self):
        waits = self.observe(b"private guest text\n" + SUCCESS, width=1)
        self.assertEqual((waits[0], waits[-1]), (150, 2))
        self.observe(SUCCESS.replace(b"\r\n", b"\n"), code=0)

    def test_all_steps_required_exactly_once_in_order(self):
        for line in LINES:
            for replacement in (b"", line * 2, b"prefix " + line, line[:-2] + b" \n"):
                with self.subTest(line=line, replacement=replacement):
                    with self.assertRaises(ValueError):
                        self.observe(SUCCESS.replace(line, replacement), width=17)
        with self.assertRaises(ValueError):
            self.observe(SUCCESS.replace(LINES[8] + LINES[9], LINES[9] + LINES[8]))

    def test_failure_or_partial_marker_even_after_complete(self):
        for invalid in (
            SUCCESS + b"HF: refused\n",
            SUCCESS + b"HF:",
            SUCCESS + b"Kernel panic",
            SUCCESS + b"Oops: fatal\n",
            SUCCESS[:-1],
            b"HF: failed\n" + SUCCESS,
        ):
            with self.subTest(end=invalid[-20:]), self.assertRaises(ValueError):
                self.observe(invalid, width=3)
        with self.assertRaises(ValueError):
            self.observe(SUCCESS, code=1)

    def test_line_and_total_byte_limits(self):
        self.observe(b"x" * 8192 + b"\n" + SUCCESS)
        for invalid in (
            b"x" * 8193 + b"\n" + SUCCESS,
            SUCCESS + b"x" * 8193,
            SUCCESS + (b"x" * 4095 + b"\n") * 256,
        ):
            with self.subTest(size=len(invalid)), self.assertRaises(ValueError):
                self.observe(invalid)

    def test_boot_deadline_cannot_be_renewed_by_output(self):
        with self.assertRaises(ValueError):
            self.observe(SUCCESS, width=1, clock=Mock(side_effect=[0, 1, 151]))
        waits = self.observe(SUCCESS, clock=Mock(side_effect=[0, 149, 149, 149]))
        self.assertEqual(waits, [1, 1])


class Host(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.bundle = self.root / "private-bundle"
        self.bundle.mkdir(mode=0o700)
        archive = io.BytesIO()
        lab.base.newc(archive, (), directories=())
        self.ramdisk = archive.getvalue()
        self.fixture()
        self.popen = MagicMock()
        self.vm = self.popen.return_value.__enter__.return_value
        self.signal = Mock(SIGTERM=15)
        self.os = Mock(environ={"PATH": "/fake/bin", "UNRELATED": "private"})
        self.os.umask.return_value = 0o022
        self.enterContext(
            patch.multiple(
                lab,
                subprocess=SimpleNamespace(
                    Popen=self.popen, DEVNULL=subprocess.DEVNULL, PIPE=subprocess.PIPE
                ),
                signal=self.signal,
                os=self.os,
            )
        )
        self.observe = self.enterContext(patch.object(lab, "observe"))
        self.stop = self.enterContext(patch.object(lab.sim.preview, "stop"))
        self.accelerator = self.enterContext(
            patch.object(lab.sim.preview, "accelerator", return_value="tcg")
        )

        def script(path, limit):
            self.assertTrue(0 < limit <= 256 << 10)
            return path.relative_to(lab.REPO).as_posix().encode()

        self.enterContext(patch.object(lab.base, "read", script))

    def fixture(self, image=IMAGE, archive=None):
        archive = self.ramdisk if archive is None else archive
        manifest = (
            f"{sha256(image).hexdigest()}  Image\n"
            f"{sha256(archive).hexdigest()}  runtime.cpio\n"
        ).encode()
        for name, data in (
            ("Image", image),
            ("runtime.cpio", archive),
            ("SHA256SUMS", manifest),
        ):
            path = self.bundle / name
            path.write_bytes(data)
            path.chmod(0o600)

    def test_stage_uses_private_copies_and_appends_only_selected_scripts(self):
        work = self.root / "work"
        work.mkdir(mode=0o700)
        lab.stage(self.bundle, work)
        self.assertEqual({p.name for p in work.iterdir()}, {"Image", "runtime.cpio"})
        for path in work.iterdir():
            self.assertFalse(path.samefile(self.bundle / path.name))
        self.assertEqual((work / "Image").read_bytes(), IMAGE)
        self.assertEqual((self.bundle / "runtime.cpio").read_bytes(), self.ramdisk)

        scripts = [
            ("init", 0o755, b"audio/headset-lab/init"),
            ("etc/main.conf", 0o644, b"audio/headset-lab/main.conf"),
            ("etc/bus.conf", 0o644, b"audio/headset-lab/bus.conf"),
        ]
        for name in (
            "lab",
            "lab_guard",
            "headset",
            "controllers",
            "blue_audio",
            "iroh_call",
        ):
            scripts.append(
                (f"opt/{name}.py", 0o644, f"audio/headset-lab/{name}.py".encode())
            )
        for name in ("voice_lab", "chat"):
            scripts.append(
                (f"opt/{name}.py", 0o644, f"iroh/chat/linux/{name}.py".encode())
            )
        expected = io.BytesIO(self.ramdisk)
        expected.seek(0, 2)
        lab.base.newc(expected, scripts, directories=("etc", "opt"))
        self.assertEqual((work / "runtime.cpio").read_bytes(), expected.getvalue())

    def refuse(self, bundle=None):
        with self.assertRaises((OSError, ValueError)):
            lab.run(bundle or self.bundle, "tcg")
        self.popen.assert_not_called()

    def test_refuse_changed_or_unexpected_bundle_before_launch(self):
        self.refuse(Path("relative"))
        alias = self.root / "alias"
        alias.symlink_to(self.bundle, target_is_directory=True)
        self.refuse(alias)
        self.bundle.chmod(0o755)
        self.refuse()
        self.bundle.chmod(0o700)
        extra = self.bundle / "other"
        extra.touch()
        self.refuse()
        extra.unlink()
        for name in ("Image", "runtime.cpio", "SHA256SUMS"):
            with self.subTest(name=name):
                path = self.bundle / name
                path.chmod(0o640)
                self.refuse()
                path.chmod(0o600)
                other = self.root / name
                other.hardlink_to(path)
                self.refuse()
                path.unlink()
                path.symlink_to(other)
                self.refuse()
                path.unlink()
                other.rename(path)
                path.write_bytes(path.read_bytes() + b"x")
                self.refuse()
                self.fixture()

    def test_valid_checksums_do_not_override_required_headers_and_alignment(self):
        for image, archive in (
            (bytes(64), self.ramdisk),
            (IMAGE, bytes(512)),
            (IMAGE, self.ramdisk + b"x"),
            (b"", self.ramdisk),
        ):
            self.fixture(image, archive)
            self.refuse()

    def test_exact_isolated_qemu_argv(self):
        for accel, cpu in (("hvf", "host"), ("kvm", "host"), ("tcg", "max")):
            expected = (
                "qemu-system-aarch64 -no-user-config -nodefaults "
                f"-machine virt,accel={accel} -cpu {cpu} -m 768M -smp 3 "
                "-nic none -display none -monitor none -serial stdio "
                "-object rng-builtin,id=rng0 -device virtio-rng-pci,rng=rng0 "
                "-no-reboot -kernel Image -initrd runtime.cpio -append"
            ).split()
            expected.append(
                "console=ttyAMA0 rdinit=/init mm.headset=1 loglevel=3 panic=0"
            )
            self.assertEqual(lab.command(accel), expected)
        for invalid in (None, "", "tcg,usb=on", "-nic user"):
            with self.assertRaises(ValueError):
                lab.command(invalid)

    def test_private_working_directory_minimal_environment_and_cleanup(self):
        def inspect(vm):
            self.assertIs(vm, self.vm)
            work = self.popen.call_args.kwargs["cwd"]
            self.assertEqual(stat.S_IMODE(work.stat().st_mode), 0o700)
            self.popen.assert_called_once_with(
                lab.command("tcg"),
                cwd=work,
                env={"PATH": "/fake/bin", "TMPDIR": str(work), "HOME": str(work)},
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
            )

        self.observe.side_effect = inspect
        lab.run(self.bundle, None)
        self.accelerator.assert_called_once_with()
        self.observe.assert_called_once_with(self.vm)
        self.stop.assert_called_once_with([self.vm])
        self.assertFalse(self.popen.call_args.kwargs["cwd"].exists())

    def test_interruption_stops_vm_restores_process_state_and_redacts_output(self):
        self.observe.side_effect = KeyboardInterrupt("private guest detail")
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            self.assertEqual(lab.main([str(self.bundle), "--accel", "hvf"]), 1)
        self.assertEqual(out.getvalue(), "")
        self.assertTrue(err.getvalue().startswith("FAIL"))
        self.assertNotIn("private", err.getvalue())
        self.os.umask.assert_has_calls([call(0o077), call(0o022)])
        self.assertEqual(
            self.signal.signal.call_args, call(15, self.signal.signal.return_value)
        )
        self.accelerator.assert_not_called()
        self.stop.assert_called_once_with([self.vm])
        self.assertFalse(self.popen.call_args.kwargs["cwd"].exists())

    def test_bad_arguments_do_not_echo_input_or_start_anything(self):
        for args in (["--accel", "private"], ["--acc", "tcg"], ["--private"]):
            err = io.StringIO()
            with redirect_stderr(err), self.assertRaises(SystemExit) as exit_code:
                lab.main([str(self.bundle), *args])
            self.assertEqual(exit_code.exception.code, 2)
            self.assertTrue(err.getvalue().startswith("FAIL"))
            self.assertNotIn("private", err.getvalue())
        self.signal.signal.assert_not_called()
        self.os.umask.assert_not_called()
        self.popen.assert_not_called()


if __name__ == "__main__":
    unittest.main()
