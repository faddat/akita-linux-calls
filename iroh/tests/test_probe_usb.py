# SPDX-License-Identifier: GPL-2.0-only
"""Offline host controller tests using generated PCM and message fixtures."""
import base64
import json
import math
import os
from pathlib import Path
import struct
import sys
import tempfile
import unittest
import wave

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "probe"))
import usb  # noqa: E402


class Fixture(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.file = Path(directory.name) / "alice-synthetic.wav"
        self.marker = b"".join(struct.pack("<h", int(sum(
            2600 * math.sin(2 * math.pi * freq * i / 8000) for freq in (697, 1209)
        ))) for i in range(16000))

    def write(self, speech, gap=bytes(1600)):
        data = self.marker + gap + speech
        with wave.open(str(self.file), "wb") as f:
            f.setparams((1, 2, 8000, 0, "NONE", ""))
            f.writeframes(data + bytes(320000 - len(data)))
        self.file.chmod(0o600)

    def test_marker_and_length(self):
        self.write(bytes(reversed(self.marker)))
        raw = usb.private_sample(self.file, 0)
        self.assertEqual(len(raw), 160000)
        with self.assertRaises(ValueError):
            usb.private_sample(self.file, 1)

    def test_gap_and_tone_fallback(self):
        for frames, gap in ((self.marker, bytes(1600)), (bytes(32000), bytes(1600)),
                            (bytes(reversed(self.marker)), b"x" * 1600)):
            self.write(frames, gap)
            with self.assertRaises(ValueError):
                usb.private_sample(self.file, 0)

    def test_privacy(self):
        self.write(bytes(reversed(self.marker)))
        self.file.chmod(0o644)
        with self.assertRaises(ValueError):
            usb.private_sample(self.file, 0)
        self.file.chmod(0o600)
        link = self.file.with_suffix(".link")
        link.symlink_to(self.file)
        with self.assertRaises(OSError):
            usb.private_sample(link, 0)
        extra = self.file.with_suffix(".extra")
        os.link(self.file, extra)
        with self.assertRaises(ValueError):
            usb.private_sample(self.file, 0)


class Protocol(unittest.TestCase):
    def sample(self):
        return dict(phase="closed", dial=False, codec="opus", got=500, count=500, seconds=9.98,
                    peak_gap_ms=21.1, pcm=base64.b64encode(bytes(usb.NBYTES)).decode("ascii"))

    def test_message_and_redaction(self):
        item = usb.line_record(json.dumps(self.sample()).encode() + b"\n", "closed")
        self.assertEqual(len(usb.unpack_result(item, False)), usb.NBYTES)
        self.assertNotIn("pcm", item)

    def test_reject_shape(self):
        for data in (b'{"phase":"ready","phase":"ready"}\n', b'{"phase":"active"}\n',
                     b'{"phase":"ready","identity":"unknown"}\n', b'{"phase":"ready"}',
                     b" " * (256 * 1024) + b"\n"):
            with self.assertRaises(ValueError):
                usb.line_record(data, "ready")

    def test_reject_media(self):
        for changed in (dict(got=True), dict(got=501), dict(got=0), dict(count=450),
                        dict(codec="pcm"), dict(seconds=float("nan")), dict(peak_gap_ms=-1),
                        dict(dial=0), dict(dial=True), dict(pcm=""), dict(pcm="?" * 213336)):
            with self.assertRaises(ValueError):
                usb.unpack_result(self.sample() | changed, False)

    def test_command_is_scoped(self):
        cmd = usb.phone_command("7.3.0-akita-lab2-test", "print('ok')", "a" * 64)
        self.assertTrue(cmd.startswith(usb.board.REPORT))
        self.assertIn("runuser -u handset", cmd)
        self.assertIn("/run/akita/lower", cmd)
        self.assertNotIn(" --loopback", cmd)
        for release, digest in (("7.3.0-other", "a" * 64),
                                ("7.3.0-akita-lab2\ntrue", "a" * 64),
                                ("7.3.0-akita-lab2", "." * 64)):
            with self.assertRaises(ValueError):
                usb.phone_command(release, "", digest)
