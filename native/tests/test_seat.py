# SPDX-License-Identifier: GPL-2.0-only
"""Synthetic display and PIN tests. No device, account, console or socket access."""
import contextlib
import io
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import board
import seat
import start_seat


class SeatFixture(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for d in ("run/akita", "proc/device-tree", "sys/block/loop0", "sys/class/drm"):
            (self.root / d).mkdir(parents=True)
        self.set_guest(False)

    def set_guest(self, virtual):
        params = "akita.lab=virt akita.panel=portrait" if virtual else "console=null"
        compat = b"linux,dummy-virt\0" if virtual else b"google,zuma-akita\0google,zuma\0"
        transport = "virt eth0 10.0.2.15" if virtual else "akita usb0 169.254.42.1"
        (self.root / "proc/cmdline").write_text(params)
        (self.root / "proc/device-tree/compatible").write_bytes(compat)
        (self.root / "run/akita/transport").write_text(transport + "\n")

    def connector(self, name, status="connected", modes="1080x2400"):
        display = self.root / "sys/class/drm" / name
        display.mkdir(exist_ok=True)
        (display / "status").write_text(status + "\n")
        (display / "modes").write_text(modes + "\n")

    def test_one_panel(self):
        self.connector("card1-DSI-1")
        self.connector("card0-Unknown-1")
        self.assertEqual(start_seat.platform_display(self.root, False), "DSI-1")

    def test_virtual(self):
        self.set_guest(True)
        self.connector("card0-Virtual-1", modes="1080x2400\n1920x1080")
        (self.root / "sys/block/mtdblock0").mkdir()
        self.assertEqual(start_seat.platform_display(self.root, True), "Virtual-1")
        with self.assertRaises(ValueError):
            start_seat.platform_display(self.root, False)

    def test_unexpected_storage(self):
        self.connector("card1-DSI-1")
        for name in ("sda", "mmcblk0", "nvme0n1", "mtdblock0", "loop0extra"):
            extra = self.root / "sys/block" / name
            extra.mkdir()
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "block device"):
                start_seat.platform_display(self.root, False)
            extra.rmdir()

    def test_transport_mismatch(self):
        self.connector("card1-DSI-1")
        (self.root / "run/akita/transport").write_text("virt eth0 10.0.2.15\n")
        with self.assertRaises(ValueError):
            start_seat.platform_display(self.root, False)

    def test_missing_wrong_mode_or_second_panel(self):
        self.connector("card0-Virtual-1")
        self.connector("card1-DSI-1", status="disconnected")
        self.connector("card2-DSI-1", modes="720x1600")
        with self.assertRaises(ValueError):
            start_seat.platform_display(self.root, False)
        self.connector("card1-DSI-1")
        self.connector("card2-DSI-2")
        with self.assertRaises(ValueError):
            start_seat.platform_display(self.root, False)

    def test_unrecognized_board(self):
        self.connector("card1-DSI-1")
        (self.root / "proc/device-tree/compatible").write_bytes(b"google,zuma-husky\0google,zuma\0")
        with self.assertRaises(ValueError):
            start_seat.platform_display(self.root, False)

    def test_seat_preserves_apps_and_compact_favorites(self):
        schemas = self.root / "usr/share/glib-2.0/schemas"
        schemas.mkdir(parents=True)
        (schemas / "gschemas.compiled").touch()
        apps = schemas / "99_akita-apps.gschema.override"
        compact = self.root / "etc/akita-compact-mode"
        compact.parent.mkdir()

        def output(*args, **kwargs):
            if args[0] == "loginctl":
                return {"Display": "c1", "Name": "handset"}[args[-2]]
            if "is-active" in args:
                return "active"
            if "gsettings" in args and "get" in args:
                return "true"
            return ""

        for mode in ("default", "apps", "virt", "akita"):
            with self.subTest(mode=mode):
                if mode == "apps":
                    apps.touch()
                elif mode in ("virt", "akita"):
                    compact.write_text(mode + "\n")
                with patch.object(start_seat, "Path", side_effect=lambda p: self.root / p.lstrip("/")), \
                        patch.object(Path, "is_socket", return_value=True), \
                        patch.object(start_seat, "output", side_effect=output) as run:
                    start_seat.start()
                settings = [c.args[c.args.index("gsettings") + 1:] for c in run.call_args_list
                            if "gsettings" in c.args]
                expected = [("get", "org.gnome.desktop.screensaver", "lock-enabled")]
                if mode == "default":
                    expected.insert(0, ("set", "sm.puri.phosh", "favorites", "['org.akita.Calls.desktop']"))
                self.assertEqual(settings, expected)
                apps.unlink(missing_ok=True)
                compact.unlink(missing_ok=True)


class PrivatePrompt(unittest.TestCase):
    def test_exactly_one_input(self):
        for value in [b"12345678\n", b"123456789012\n"]:
            self.assertEqual(start_seat.read_pin(io.BytesIO(value)), value)
        for value in [b"1234567\n", b"1234567890123\n", b"12345678", b"12345678\nx", b"1234abcd\n", b"12345678\n\n"]:
            with self.subTest(length=len(value)), self.assertRaises(ValueError):
                start_seat.read_pin(io.BytesIO(value))

    def test_private_terminal_required(self):
        with patch.object(seat.sys, "stdin") as console, patch.object(seat.getpass, "getpass") as read:
            console.isatty.return_value = False
            with self.assertRaises(ValueError):
                seat.prompt()
            read.assert_not_called()
            console.isatty.return_value = True
            read.side_effect = [seat.getpass.GetPassWarning("echo")]
            with self.assertRaises(ValueError):
                seat.prompt()

    def test_matching_prompts(self):
        with patch.object(seat.sys, "stdin") as console, patch.object(seat.getpass, "getpass") as read:
            console.isatty.return_value = True
            read.side_effect = ["12345678", "87654321"]
            with self.assertRaisesRegex(ValueError, "differ"):
                seat.prompt()
            read.side_effect = ["12345678", "12345678"]
            self.assertEqual(seat.prompt(), b"12345678\n")

    def test_board_checked_before_secret(self):
        info = {"host_pub": "ssh-ed25519 AAAA test", "release": "test-akita-lab"}
        ready = subprocess.CompletedProcess([], 0, b"AKITA_MANJARO other\n", b"")
        temp = b"58791206\n"
        with patch.object(board.subprocess, "run") as run, patch.object(board, "require_link") as check, \
                patch.object(seat, "prompt", return_value=temp) as prompt, contextlib.redirect_stdout(io.StringIO()) as log:
            run.return_value = ready
            with self.assertRaises(RuntimeError):
                board.transfer(Path("."), info, "usb1", False, start_seat=True)
            prompt.assert_not_called()
            with self.assertRaises(ValueError):
                board.transfer(Path("."), info, "usb1", True, start_seat=True)
            ready.stdout = b"AKITA_MANJARO test-akita-lab\n"
            run.reset_mock()
            check.reset_mock()
            run.side_effect = [ready, subprocess.CompletedProcess([], 0, b"AKITA_PHOSH_STARTED\n", b"")]
            board.transfer(Path("."), info, "usb1", False, start_seat=True)
            prompt.assert_called_once()
            self.assertEqual(check.call_count, 2)
            self.assertEqual([c.args[0][-1] for c in run.call_args_list], [board.REPORT, seat.AKITA])
            self.assertEqual(run.call_args.kwargs["input"], temp)
            self.assertNotIn(temp.strip().decode(), repr(run.call_args.args) + log.getvalue())

    def test_no_forwarding_failure_text(self):
        with self.assertRaisesRegex(RuntimeError, "acknowledgement") as exc:
            seat.check_started(subprocess.CompletedProcess([], 1, b"synthetic info", b"secret"))
        self.assertNotIn("secret", str(exc.exception))


if __name__ == "__main__":
    unittest.main()
