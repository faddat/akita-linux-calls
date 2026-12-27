# SPDX-License-Identifier: MIT
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from audio.tools.usb_headset_readiness import inspect_tree, main


class UsbHeadsetReadinessTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.sys = self.root / "sys"
        self.dev = self.root / "dev"
        self.devices = self.sys / "devices"
        self.sound = self.sys / "class" / "sound"
        self.snd = self.dev / "snd"
        self.sound.mkdir(parents=True)
        self.snd.mkdir(parents=True)

        self.root_hub = self.devices / "platform" / "xhci-test" / "usb1"
        self.usb_device = self.root_hub / "1-1"
        self.interface = self.usb_device / "1-1:1.0"
        self.interface.mkdir(parents=True)
        (self.root_hub / "bDeviceClass").write_text("09\n")
        (self.root_hub / "devnum").write_text("1\n")
        (self.interface / "bInterfaceClass").write_text("01\n")

    def tearDown(self):
        self.temp.cleanup()

    def add_card(self, number=0, capture=True, playback=True):
        card = self.sound / f"card{number}"
        card.mkdir()
        (card / "device").symlink_to(self.interface, target_is_directory=True)
        for direction, enabled in (("c", capture), ("p", playback)):
            if enabled:
                pcm_device = f"pcmC{number}D0{direction}"
                (self.sound / pcm_device).touch()
                (self.snd / pcm_device).touch()

    def test_verified_usb_audio_host_duplex_is_ready(self):
        self.add_card()
        result = inspect_tree(self.sys, self.dev)
        self.assertTrue(result["usb_host_audio_topology_verified"])
        self.assertTrue(result["duplex_pcm_nodes_present_on_same_usb_device"])
        self.assertTrue(result["host_headset_audio_ready"])
        self.assertEqual(result["capture_pcm_node_count"], 1)
        self.assertEqual(result["playback_pcm_node_count"], 1)
        self.assertFalse(result["pcm_streams_opened"])
        self.assertFalse(result["mixer_controls_read_or_written"])

    def test_capture_only_usb_card_is_not_duplex_ready(self):
        self.add_card(capture=True, playback=False)
        result = inspect_tree(self.sys, self.dev)
        self.assertTrue(result["usb_host_audio_topology_verified"])
        self.assertFalse(result["duplex_pcm_nodes_present_on_same_usb_device"])
        self.assertFalse(result["host_headset_audio_ready"])

    def test_non_audio_usb_interface_is_ignored(self):
        self.add_card()
        (self.interface / "bInterfaceClass").write_text("ff\n")
        result = inspect_tree(self.sys, self.dev)
        self.assertFalse(result["usb_host_audio_topology_verified"])
        self.assertFalse(result["host_headset_audio_ready"])

    def test_non_host_typec_role_blocks_ready_result(self):
        self.add_card()
        role = self.sys / "class" / "typec" / "port0"
        role.mkdir(parents=True)
        (role / "data_role").write_text("[device] host\n")
        result = inspect_tree(self.sys, self.dev)
        self.assertEqual(result["observed_data_roles"], ["device"])
        self.assertFalse(result["host_headset_audio_ready"])

    def test_missing_pcm_device_node_is_not_ready(self):
        self.add_card()
        (self.snd / "pcmC0D0p").unlink()
        result = inspect_tree(self.sys, self.dev)
        self.assertFalse(result["duplex_pcm_nodes_present_on_same_usb_device"])
        self.assertFalse(result["host_headset_audio_ready"])

    def test_json_never_reports_usb_identity_or_path(self):
        self.add_card()
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            with mock.patch("sys.argv", ["usb-headset-readiness", "--sys-root",
                                           str(self.sys), "--dev-root",
                                           str(self.dev), "--json"]):
                self.assertEqual(main(), 0)
        rendered = stdout.getvalue()
        self.assertNotIn(str(self.usb_device), rendered)
        self.assertNotIn("idVendor", rendered)
        self.assertTrue(json.loads(rendered)["host_headset_audio_ready"])


if __name__ == "__main__":
    unittest.main()
