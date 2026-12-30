# SPDX-License-Identifier: GPL-2.0-only
"""Offline checks for the sample generator. No binaries or media files."""

from io import BytesIO
from pathlib import Path
import struct
import sys
import unittest
from unittest.mock import patch
import wave
from xml.etree import ElementTree

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from native.apps.samples import generate  # noqa: E402


class SampleTests(unittest.TestCase):
    def test_vector_scene_is_repeatable_and_self_contained(self):
        frames = [generate.scene(t) for t in (0, 3, 6)]
        self.assertEqual(len(set(frames)), 3)
        self.assertEqual(frames[1], generate.scene(3))
        for frame in frames:
            root = ElementTree.fromstring(frame)
            self.assertEqual(root.get("viewBox"), "0 0 800 500")
            for node in root.iter():
                self.assertNotIn(node.tag.split("}")[-1], ("image", "script"))
                for key, value in node.attrib.items():
                    if key.endswith("href"):
                        self.assertTrue(value.startswith("#"))

    def test_only_samples_pass_from_wav_to_encoder(self):
        buf = BytesIO()
        with wave.open(buf, "wb") as wav:
            wav.setparams((1, 2, 22050, 0, "NONE", ""))
            wav.writeframes(struct.pack("<hh", 200, -200) * 44100)
        buf.seek(0)
        with (
            wave.open(buf, "rb") as reader,
            patch.object(generate.wave, "open", return_value=reader),
            patch.object(generate, "run") as encode,
        ):
            generate.audio(Path("out"), Path("source.wav"))
        encode.assert_called_once()
        args = encode.call_args.args[0]
        self.assertNotIn("source.wav", args)
        self.assertIn("-map_metadata", args)
        for tag in (
            "track=1",
            "artist=Manjaro ARM",
            "album_artist=Manjaro ARM",
            "title=Dawn Check",
            "album=Mountain Light",
        ):
            self.assertIn(tag, args)
        raw = encode.call_args.kwargs["input"]
        hz = 22050
        chirp = raw[2 * hz // 5 : 6 * hz // 5]
        self.assertTrue(any(chirp))
        self.assertFalse(any(raw[6 * hz // 5 : 11 * hz // 5]))
        self.assertEqual(struct.unpack_from("<hh", raw, 11 * hz // 5), (15000, -15000))
        self.assertFalse(any(raw[-hz:]))


if __name__ == "__main__":
    unittest.main()
