# SPDX-License-Identifier: GPL-2.0-only
"""First-boot checks with synthetic file metadata and processes. No account changes."""
from contextlib import redirect_stdout
import io
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from compact import first_boot as boot, stage  # noqa: E402
import connector  # noqa: E402

AKITA = b"google,zuma-akita\0google,zuma\0"
VIRT = b"linux,dummy-virt\0"
ARGS = b"console=null akita.lab=virt akita.panel=portrait akita.peer=1 net.ifnames=0"


class ProfileTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.meta = SimpleNamespace(st_mode=stat.S_IFREG | 0o444, st_uid=0, st_gid=0)
        self.fixture("akita", AKITA, b"console=null")

    def fixture(self, name, dt, args):
        mode = (name + "\n").encode()
        for file, data in (("etc/akita-compact-mode", mode), ("run/akita/model", mode),
                           ("run/akita/boot-source", b"embedded\n"), ("proc/device-tree/compatible", dt),
                           ("proc/cmdline", args)):
            path = self.root / file
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_bytes(data)

    def profile(self):
        with patch.object(Path, "lstat", return_value=self.meta):
            return boot.model(self.root)

    def test_two_different_profiles(self):
        self.assertEqual(self.profile(), "akita")
        with patch.object(connector, "_query_panel", return_value=True) as query:
            self.assertTrue(connector.query_embedded(self.root))
            query.assert_called_once_with(self.root)
            for peer in (b"1", b"2"):
                self.fixture("virt", VIRT, ARGS.replace(b"peer=1", b"peer=" + peer))
                self.assertEqual(self.profile(), "virt")
                with self.assertRaises(ValueError):
                    connector.query_embedded(self.root)
            query.assert_called_once()

    def test_missing_duplicated_and_crossed_profiles(self):
        for name, dt, args in (
            ("virt", AKITA, ARGS), ("akita", VIRT, b""), ("virt", VIRT, ARGS + b" akita.lab=virt"),
            ("virt", VIRT, ARGS + b" akita.panel=portrait"), ("virt", VIRT, ARGS + b" akita.peer=2"),
            ("virt", VIRT, ARGS.replace(b"peer=1", b"peer=3")), ("virt", VIRT, b"akita.lab=virt"),
            ("akita", AKITA, b"akita.lab=real"), ("akita", AKITA, b"akita.peer=0"),
            ("akita", AKITA, b"akita.panel=portrait"), ("akita", AKITA, b"--"),
            ("other", AKITA, b""), ("akita", AKITA + b"extra\0", b""),
        ):
            self.fixture(name, dt, args)
            with self.subTest(name=name, compatible=dt, args=args), self.assertRaises(ValueError):
                self.profile()
        self.fixture("akita", AKITA, b"")
        (self.root / "run/akita/boot-source").write_bytes(b"stream\n")
        with self.assertRaises(ValueError):
            self.profile()

    def test_marker_is_read_only_and_root_owned(self):
        for mode, uid, gid in ((stat.S_IFLNK | 0o444, 0, 0), (stat.S_IFREG | 0o644, 0, 0),
                               (stat.S_IFREG | 0o444, 1000, 0), (stat.S_IFREG | 0o444, 0, 1000)):
            self.meta = SimpleNamespace(st_mode=mode, st_uid=uid, st_gid=gid)
            with self.assertRaises(ValueError):
                self.profile()

    def test_invalid_stage_inputs_rejected_before_writing(self):
        for mode, usb in (("virt", True), ("unknown", False), ("akita", False)):
            with self.assertRaises(ValueError):
                stage.configure(self.root, self.root, self.root, mode, usb, {})
        self.assertFalse((self.root / stage.LIB).exists())
        with self.assertRaisesRegex(ValueError, "Silent calls"):
            stage.configure(self.root, self.root, self.root, "akita", False, {}, silent=True)
        with self.assertRaisesRegex(ValueError, "Unsupported compact mode"):
            stage.configure(self.root, self.root, self.root, "virt", False, {}, wireless=[self.root, self.root])

    def test_assembly_refuses_unrecognized_parameters(self):
        path = stage.HERE / "assemble.sh"
        for args in ([], ["other", "s", "k", "t"], ["virt", "s", "k", "t", "--usb-network"],
                     ["virt", "s", "k", "t", "--wifi-lan", "/one", "/two"],
                     ["akita", "s", "k", "t", "--silent-calls"],
                     ["virt", "s", "k", "t", "--silent-calls", "--wifi-lan", "/one", "/two"],
                     ["akita", "s", "k", "t", "--wifi-lan", "relative", "/two"],
                     ["akita", "s", "k", "t", "--usb-network", "--wifi-lan", "/one"],
                     ["akita", "s", "k", "t", "--flash"]):
            result = subprocess.run(["bash", path, *args], capture_output=True, timeout=4)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(b"Compact build refused", result.stderr)


class ActivationTests(unittest.TestCase):
    def test_lock_request_must_match_single_running_shell(self):
        exe = "/usr/lib/phosh/phosh"
        args = exe.encode() + b"\0--locked\0"
        running = [(156, exe)]
        for fields, tasks, cmdline, expected in (
            (b"Active=yes\nUser=1000", running, args, True),
            (b"Active=yes\nUser=1000", running, args + b"--unlocked\0", False),
            (b"Active=yes\nUser=1000", running, exe.encode() + b"\0", False),
            (b"Active=no\nUser=1000", running, args, False),
            (b"Active=yes\nUser=0", running, args, False),
            (b"Active=yes\nUser=1000", [], args, False),
            (b"Active=yes\nUser=1000", running * 2, args, False),
        ):
            with patch.object(boot, "command", side_effect=[b"c3", fields]), \
                    patch.object(boot, "handset_processes", return_value=tasks), \
                    patch.object(Path, "read_bytes", return_value=cmdline):
                self.assertEqual(boot.locked_start(), expected)
        with patch.object(boot, "command", return_value=b"../3") as cmd:
            self.assertFalse(boot.locked_start())
            cmd.assert_called_once()

    def test_relock_even_on_stop_timeout(self):
        timeout = subprocess.TimeoutExpired("systemctl", 20)
        with patch.object(boot, "command", side_effect=[timeout, b"", b"handset L"]) as command:
            with self.assertRaises(subprocess.TimeoutExpired):
                boot.revoke()
            self.assertEqual(command.call_args_list[-2:],
                             [call("passwd", "-l", "handset"), call("passwd", "-S", "handset")])
        with patch.object(boot, "command", side_effect=[b"", b"", b"handset P"]), self.assertRaises(ValueError):
            boot.revoke()

    def test_password_frame_is_erased_on_failure(self):
        frame = []

        def receive(*args, **kwargs):
            self.assertEqual(args, ("chpasswd",))
            frame.append(kwargs["input"])
            self.assertEqual(bytes(frame[0]), b"handset:12345678\n")
            raise OSError

        with patch.object(boot, "command", side_effect=receive), self.assertRaises(OSError):
            boot.set_password(memoryview(b"12345678\n"))
        self.assertEqual(frame[0], bytes(17))

    def test_cancel_recheck_and_rollback(self):
        # Exercise the real transaction while stubbing all OS operations.
        for failure in ("cancel", "recheck", "password", "session", "lock", "none"):
            with self.subTest(failure=failure):
                self.activation(failure)

    def activation(self, failure):
        seat = {name: Mock() for name in ("check_runtime", "connected_display", "configure", "start")}
        seat["connected_display"].return_value = "Virtual-1"
        if failure == "recheck":
            seat["check_runtime"].side_effect = [None, ValueError()]
        if failure == "session":
            seat["start"].side_effect = RuntimeError()
        captured = []

        def enter(_display, virtual, buf):
            self.assertTrue(virtual)
            captured.append(buf)
            buf[:9] = b"12345678\n"
            if failure == "cancel":
                raise ValueError
            return 9

        def wait(_check, seconds):
            if seconds == 12 and failure == "lock":
                raise TimeoutError
            return True

        stream = io.StringIO()
        with redirect_stdout(stream), patch.object(boot, "os") as system, patch.object(boot, "resource"), \
                patch.object(boot, "Path") as path, patch.object(boot, "model", return_value="virt"), \
                patch.object(boot, "get_pin", side_effect=enter), patch.object(boot, "RUNTIME") as runtime, \
                patch.object(boot, "handset_processes", return_value=[]), patch.object(boot, "revoke") as revoke, \
                patch.object(boot, "wait_for", side_effect=wait), patch.object(boot, "set_password") as password, \
                patch.object(boot.runpy, "run_path", return_value=seat), patch.object(sys, "argv", ["fixture"]):
            system.getuid.return_value = system.geteuid.return_value = 0
            system.uname.return_value.release = boot.RELEASE
            system.path.lexists.return_value = runtime.exists.return_value = False
            if failure == "password":
                password.side_effect = OSError()
            self.assertEqual(boot.main(), int(failure != "none"))
            self.assertEqual(password.called, failure not in ("cancel", "recheck"))
            self.assertEqual(revoke.called, failure in ("password", "session", "lock"))
            self.assertEqual(call("/run/akita/seat-ready") in path.call_args_list, failure == "none")
        self.assertEqual(captured[0], bytes(14))
        self.assertNotIn("12345678", stream.getvalue())


if __name__ == "__main__":
    unittest.main()
