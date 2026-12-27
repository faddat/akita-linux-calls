# SPDX-License-Identifier: MIT
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from audio.tools.alsa_readiness import TARGET_CARD_ID, inspect_tree, main


class ReadinessTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.sys = self.root / "sys"
        self.dev = self.root / "dev"
        self.sound = self.sys / "class" / "sound"
        self.snd = self.dev / "snd"
        self.sound.mkdir(parents=True)
        self.snd.mkdir(parents=True)

    def tearDown(self):
        self.temp.cleanup()

    def card(self, number, card_id=TARGET_CARD_ID, capture=True, playback=False,
             control=True, device=8):
        (self.sound / f"card{number}").mkdir()
        (self.sound / f"card{number}" / "id").write_text(card_id)
        if capture:
            (self.sound / f"pcmC{number}D{device}c").touch()
        if playback:
            (self.sound / f"pcmC{number}D0p").touch()
        if control:
            (self.snd / f"controlC{number}").touch()

    def test_capture_only_endpoint(self):
        self.card(0, card_id="googleakitaaocc")
        result = inspect_tree(self.sys, self.dev)
        self.assertTrue(result["capture_endpoint_present"])
        self.assertTrue(result["expected_capture_pcm8_present"])
        self.assertFalse(result["playback_endpoint_present"])
        self.assertEqual(result["capture_pcm_count"], 1)
        self.assertEqual(result["speaker_safety_gate"],
                         "not_checked_by_this_read_only_inventory")

    def test_pcm_zero_does_not_match_ep1_number(self):
        self.card(0, device=0)
        result = inspect_tree(self.sys, self.dev)
        self.assertTrue(result["capture_endpoint_present"])
        self.assertFalse(result["expected_capture_pcm8_present"])

    def test_id_collision_needs_explicit_override(self):
        self.card(0, card_id="googleakitaao_1")
        self.assertFalse(inspect_tree(self.sys, self.dev)["target_card_present"])
        override = inspect_tree(self.sys, self.dev, "googleakitaao_1")
        self.assertTrue(override["expected_capture_pcm8_present"])

    def test_pcm8_requires_matching_control_on_the_same_card(self):
        self.card(0, control=False)
        self.card(1, card_id="other")
        self.assertFalse(inspect_tree(self.sys, self.dev)["expected_capture_pcm8_present"])

    def test_unrelated_card_is_ignored(self):
        self.card(0, card_id="unrelated", capture=True, playback=True)
        result = inspect_tree(self.sys, self.dev)
        self.assertFalse(result["target_card_present"])
        self.assertEqual(result["capture_pcm_count"], 0)
        self.assertEqual(result["playback_pcm_count"], 0)

    def test_missing_control_prevents_endpoint_presence(self):
        self.card(0, capture=True, playback=True, control=False)
        result = inspect_tree(self.sys, self.dev)
        self.assertFalse(result["capture_endpoint_present"])
        self.assertFalse(result["playback_endpoint_present"])

    def test_json_output_does_not_echo_card_id(self):
        self.card(0)
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            with mock.patch("sys.argv", ["alsa-readiness", "--sys-root",
                                           str(self.sys), "--dev-root",
                                           str(self.dev), "--json"]):
                self.assertEqual(main(), 0)
        rendered = stdout.getvalue()
        self.assertNotIn(TARGET_CARD_ID, rendered)
        self.assertTrue(json.loads(rendered)["capture_endpoint_present"])


if __name__ == "__main__":
    unittest.main()
