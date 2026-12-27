# SPDX-License-Identifier: GPL-2.0-only
"""Generated XML only. The test suite requires no vendor inputs or audio devices."""

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET

from audio.comparison.compare import compare, main


MIXER = "mixer_paths_aidl.xml"
PLATFORM = "audio_platform_configuration.xml"
IDS = "BUILDIN MIC ID CAPTURE LIST"
GAIN = "MIC Record Soft Gain (dB)"


def fixture(root, model, ids):
    directory = root / model
    directory.mkdir()
    platform = ET.Element("audioPlatformConfiguration")
    mics = ET.SubElement(platform, "microphones")
    for i, address in enumerate(("bottom", "back")):
        mic = ET.SubElement(
            mics,
            "microphone",
            location="MAINBODY",
            group="3",
            indexInTheGroup=str(i),
            id="unused-test-attribute",
        )
        ET.SubElement(mic, "device", type="IN_MICROPHONE", address=address)
    ET.SubElement(mics, "microphone", location="PERIPHERAL")
    ET.SubElement(
        platform, "{http://www.w3.org/2001/XInclude}include", href="absent.xml"
    )
    ET.ElementTree(platform).write(directory / PLATFORM)

    mixer = ET.Element("mixer")

    def path(name):
        return ET.SubElement(mixer, "path", name=name)

    def selector(parent, values):
        for slot in (1, 3, 0, 2):
            ET.SubElement(
                parent, "ctl", name=IDS, id=str(slot), value=str(values[slot])
            )

    selector(mixer, [-1] * 4)
    for side in ("RX", "TX"):
        ET.SubElement(mixer, "ctl", name=f"TDM_0_{side} Chan", value="Four")
    for source in ("microphones", "back-microphones"):
        normal = path(source)
        ET.SubElement(normal, "path", name="test-selection")
        ET.SubElement(normal, "ctl", name=GAIN, value="5")
        voice = path(source + " (VOICE)")
        ET.SubElement(voice, "path", name=source)
        ET.SubElement(voice, "ctl", name=GAIN, value="1")
        communication = path(source + " (VOICE_COMMUNICATION,VOICE)")
        ET.SubElement(communication, "path", name=source + " (VOICE)")
        for sink, port in (
            ("primary-capture", "EP1"),
            ("voip-capture", "VOIP"),
            ("voip-gsenet-capture", "VOIP"),
            ("voice-call-uplink", "EP4"),
        ):
            route = path(f"{source} -> {sink}-0")
            ET.SubElement(
                route, "ctl", name=f"{port} TX Mixer INTERNAL_MIC_TX", value="1"
            )
            if "gsenet" in sink:
                ET.SubElement(route, "ctl", name="Incall Capture Stream3", value="3MIC")
    for sink in ("speaker", "speaker-earpiece"):
        ET.SubElement(
            path("voice-call-downlink-0 -> " + sink),
            "ctl",
            name="TDM_0_RX Mixer EP5",
            value="1",
        )
    selector(path("test-selection"), ids)
    selector(path("usb-microphones"), [9, 8, 7, 6])
    ET.SubElement(path("unrelated"), "ctl", name="other", value="unused-test-attribute")
    ET.ElementTree(mixer).write(directory / MIXER)


class ComparisonTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        fixture(self.root, "husky", [4, 6, 7, -1])
        fixture(self.root, "akita", [4, 6, -1, -1])
        self.file = self.root / "husky" / MIXER

    def test_indices_aliases_and_unrelated_routes(self):
        result = compare(self.root)
        self.assertEqual(
            result["differences"],
            {
                f"{source}.{preset}_ids": {
                    "husky": [4, 6, 7, -1],
                    "akita": [4, 6, -1, -1],
                }
                for source in ("microphones", "back-microphones")
                for preset in ("normal", "voice", "communication")
            },
        )
        common = result["shared"]
        self.assertEqual(common["startup_ids"], [-1] * 4)
        self.assertEqual(common["tdm_0_tx_channels"], 4)
        self.assertEqual(len(common["platform_mics"]), 2)
        self.assertTrue(common["microphones.gsenet_3mic_mode"])
        self.assertTrue(common["microphones.voice_soft_gain_differs_from_record"])
        self.assertTrue(common["microphones.primary_ep1"])
        self.assertTrue(common["back-microphones.voip"])
        self.assertTrue(common["microphones.call_uplink_ep4"])
        self.assertTrue(common["speaker-earpiece.call_downlink_ep5"])
        self.assertNotIn("unused-test-attribute", json.dumps(result))

    def test_override_after_reference_and_changed_call_edge(self):
        tree = ET.parse(self.file)
        voice = tree.find("path[@name='microphones (VOICE)']")
        ET.SubElement(voice, "ctl", name=IDS, id="2", value="-1")
        route = tree.find("path[@name='microphones -> voice-call-uplink-0']/ctl")
        route.set("value", "0")
        tree.write(self.file)
        report = compare(self.root)
        self.assertEqual(
            report["shared"]["microphones.communication_ids"], [4, 6, -1, -1]
        )
        self.assertIn("microphones.normal_ids", report["differences"])
        self.assertIn("back-microphones.voice_ids", report["differences"])
        self.assertEqual(
            report["differences"]["microphones.call_uplink_ep4"],
            {"husky": False, "akita": True},
        )

    def test_platform_descriptors_are_independent_of_mixer_width(self):
        platform = self.root / "akita" / PLATFORM
        tree = ET.parse(platform)
        extra = ET.SubElement(
            tree.find("microphones"),
            "microphone",
            location="MAINBODY",
            group="3",
            indexInTheGroup="2",
        )
        ET.SubElement(extra, "device", type="IN_MICROPHONE", address="top")
        tree.write(platform)
        report = compare(self.root)
        differences = report["differences"]
        self.assertEqual(len(differences["platform_mics"]["akita"]), 3)
        self.assertEqual(differences["microphones.normal_ids"]["akita"], [4, 6, -1, -1])
        self.assertEqual(report["shared"]["tdm_0_rx_channels"], 4)

    def test_incomplete_ambiguous_or_recursive_paths(self):
        for issue in ("missing", "duplicate", "cycle", "unresolved", "duplicate-path"):
            with self.subTest(issue=issue):
                tree = ET.parse(self.file)
                selection = tree.find("path[@name='test-selection']")
                if issue == "missing":
                    selection.remove(selection[0])
                elif issue == "duplicate":
                    selection[0].set("id", selection[1].get("id"))
                elif issue == "duplicate-path":
                    ET.SubElement(tree.getroot(), "path", name="test-selection")
                else:
                    ET.SubElement(
                        selection,
                        "path",
                        name="microphones" if issue == "cycle" else "unknown",
                    )
                original = self.file.read_bytes()
                tree.write(self.file)
                with self.assertRaises(ValueError):
                    compare(self.root)
                self.file.write_bytes(original)

    def test_rejects_entities_and_symlinks(self):
        original = self.file.read_bytes()
        self.file.write_bytes(b'<!DOCTYPE mixer [<!ENTITY test "x">]>' + original)
        with self.assertRaises(ValueError):
            compare(self.root)
        self.file.unlink()
        self.file.symlink_to(self.root / "akita" / MIXER)
        with self.assertRaises(ValueError):
            compare(self.root)

    def test_cli_does_not_emit_paths_or_xml(self):
        for valid in (True, False):
            stdout, stderr = StringIO(), StringIO()
            if not valid:
                self.file.write_text("<unused-test-attribute")
            with (
                patch("sys.argv", ["compare", str(self.root)]),
                redirect_stdout(stdout),
                redirect_stderr(stderr),
            ):
                if valid:
                    main()
                    self.assertEqual(json.loads(stdout.getvalue()), compare(self.root))
                else:
                    with self.assertRaises(SystemExit) as failure:
                        main()
                    self.assertEqual(failure.exception.code, 1)
            for output in (stdout.getvalue(), stderr.getvalue()):
                self.assertNotIn(str(self.root), output)
                self.assertNotIn("unused-test-attribute", output)
