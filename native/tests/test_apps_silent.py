# SPDX-License-Identifier: GPL-2.0-only
"""Only inert local data and mocks. Never start a helper or write guest paths."""
import hashlib
import io
import json
from pathlib import Path
import shlex
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from apps import silent, silent_install as guest


def fixture(voice=True):
    data = bytearray(4096)
    data[:7] = b"\x7fELF\x02\x01\x01"
    struct.pack_into("<HHIQQ", data, 16, 2, 183, 1, 0x400100, 64)
    struct.pack_into("<HHH", data, 52, 64, 56, 1)
    struct.pack_into("<IIQQQQQQ", data, 64, 1, 5, 0, 0x400000, 0, 4096, 4096, 4096)
    if voice:
        data[1024:1051] = b"--voice-version voice_frame"
    return data


class SilentDesktop(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name).resolve() / "mock helper"
        self.helper = fixture()
        self.digest = hashlib.sha256(self.helper).hexdigest()
        self.path.write_bytes(self.helper)
        self.path.chmod(0o700)

    def bundle(self):
        return silent.prepare(str(self.path), self.digest)

    def test_fixed_assets_no_live_backend(self):
        source, meta, body = self.bundle()
        compile(source, "<guest>", "exec")
        files = guest.read_bundle(meta, io.BytesIO(body))
        self.assertEqual(tuple(files), guest.FILES)
        self.assertEqual(files["mm-chat"], self.helper)
        self.assertNotIn("voice_alsa.py", files)
        self.assertIn(b"class Synthetic", files["voice_fixture.py"])
        self.assertIn(b"audio_factory=Silent", files["voice_demo.py"])
        self.assertIn(b"Icon=/usr/local/lib/akita/call-preview/FullCalls.svg", files[guest.APP.name])
        self.assertIn(b"Exec=/usr/bin/python3 -I -B /usr/local/lib/akita/call-preview/voice_demo.py --voice\n",
                      files[guest.APP.name])
        self.assertNotIn(str(self.path), source + meta)

    def test_unsafe_and_text_helpers_refused(self):
        with self.assertRaisesRegex(ValueError, "digest"):
            silent.prepare(str(self.path), "f" * 64)
        self.path.chmod(0o600)
        with self.assertRaises(ValueError):
            self.bundle()
        self.path.chmod(0o700)
        self.path.write_bytes(fixture(False))
        with self.assertRaisesRegex(ValueError, "voice-enabled"):
            silent.prepare(str(self.path), hashlib.sha256(self.path.read_bytes()).hexdigest())

    def test_validate_all_bytes_before_writing(self):
        _, meta, body = self.bundle()
        rows = json.loads(meta)
        with patch.object(guest, "verify_guest"), patch.object(guest.os, "umask"), \
                patch.object(Path, "mkdir") as create, patch.object(guest, "put") as put:
            for data in (body[:-1], body + b"x", b"x" + body[1:]):
                with self.assertRaises(ValueError):
                    guest.install("1", meta, io.BytesIO(data))
            for row in (True, 1.0, -1, 0, (64 << 20) + 1, "../x"):
                with self.subTest(size=row), self.assertRaises(ValueError):
                    guest.read_bundle(json.dumps([[row, "f" * 64]] + rows[1:]), io.BytesIO(body))
            for shape in ([], {}, [True] + rows[1:], rows[:-1], rows + rows, rows[::-1]):
                with self.assertRaises(ValueError):
                    guest.read_bundle(json.dumps(shape), io.BytesIO(body))
            create.assert_not_called()
            put.assert_not_called()

    def test_no_install_outside_fresh_arm_guest(self):
        with patch.object(guest.os, "getuid", return_value=0), patch.object(guest.os, "geteuid", return_value=0), \
                patch.object(guest.platform, "machine", return_value="aarch64"), \
                patch.object(Path, "read_bytes", return_value=b"google,akita\0") as board:
            for peer in ("1", "2", "3", "bad"):
                with self.assertRaises(ValueError):
                    guest.verify_guest(peer)
            self.assertEqual(board.call_count, 2)

    def test_command_contains_only_fixed_code_and_metadata(self):
        bundle = self.bundle()
        ssh = Mock(return_value=subprocess.CompletedProcess([], 0, guest.OK))
        silent.install(ssh, "two", bundle)
        name, args = ssh.call_args.args
        self.assertEqual(name, "two")
        self.assertEqual(len(args), 1)
        self.assertEqual(shlex.split(args[0]), ["/usr/bin/python3", "-IB", "-c", bundle[0], "2", bundle[1]])
        self.assertEqual(ssh.call_args.kwargs, dict(input=bundle[2], timeout=75))
        for result in (subprocess.CompletedProcess([], 1, guest.OK, b"private"),
                       subprocess.CompletedProcess([], 0, guest.OK + b"private"),
                       subprocess.TimeoutExpired("private", 5)):
            ssh.side_effect = [result]
            with self.assertRaisesRegex(RuntimeError, r"^Phone one refused the silent preview$"):
                silent.install(ssh, "one", bundle)

    def test_link_retry_is_bounded_and_precedes_helper_probe(self):
        failed = subprocess.CalledProcessError(1, "link")
        with patch.object(guest.time, "monotonic", side_effect=[0, 0.2, 0, 8.1]), \
                patch.object(guest.time, "sleep") as delay, \
                patch.object(guest, "handset", side_effect=[failed, b"", failed]) as call:
            guest.wait_link("2")
            delay.assert_called_once_with(0.25)
            self.assertEqual(call.call_args.args[0][-1], "10.77.0.2")
            with self.assertRaises(subprocess.CalledProcessError):
                guest.wait_link("1")
            self.assertTrue(all(args.args[0][0] == "/usr/bin/python3" for args in call.call_args_list))


if __name__ == "__main__":
    unittest.main()
