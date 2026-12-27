# SPDX-License-Identifier: GPL-2.0-only
"""Tests use a temporary DTB and local text files only."""

from copy import deepcopy
from pathlib import Path
from shutil import which
from struct import pack
import unittest

from audio.capture.contract import (
    AOC,
    AUDIO,
    CARD,
    LINKS,
    MODEL,
    OFF,
    check_sources,
    check_tree,
    check_ucm,
    compile_candidate,
)
from audio.tools.alsa_readiness import TARGET_CARD_ID
from fetch import BOARD
from tree import nums, tree


class UcmTests(unittest.TestCase):
    def test_ucm_and_sysfs_use_different_names(self):
        # snd_card.shortname[32] -> copy_valid_id_string -> snd_card.id[16]
        self.assertEqual(
            TARGET_CARD_ID, "".join(c for c in MODEL[:31] if c.isalnum())[:15]
        )
        profile = (AUDIO / "ucm2/Google/akita-capture-only/HiFi.conf").read_text()
        check_ucm(profile)
        for old, new in [
            ("EP1 capture", "EP4 capture"),
            ("CaptureRate 48000", "CaptureRate 96000"),
            ("CaptureChannels 2", "CaptureChannels 1"),
            ("0,1,-1,-1", "0,1,2,3"),
            ("INTERNAL_MIC_TX", "TDM_0_TX"),
            ("DisableSequence", "EnableSequence"),
            ("CapturePriority", "PlaybackPriority"),
        ]:
            with self.subTest(old=old), self.assertRaises(ValueError):
                check_ucm(profile.replace(old, new))


@unittest.skipUnless(
    (BOARD / "zuma-akita.dts").is_file() and which("clang") and which("dtc"),
    "local fetch.py references, clang and dtc required for offline DT compilation",
)
class CaptureContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.nodes = compile_candidate()

    def test_disabled_candidate(self):
        check_tree(self.nodes)
        check_sources()

    def test_dependencies_stay_disabled(self):
        for path in OFF:
            with (
                self.subTest(path=path),
                self.assertRaisesRegex(ValueError, "disabled"),
            ):
                changed = deepcopy(self.nodes)
                del changed[path]["status"]
                check_tree(changed)

    def test_wrong_port_or_parent_fails(self):
        for path in LINKS:
            cpu = path + "/cpu"
            handle, port = nums(self.nodes[cpu]["sound-dai"])
            for ph, cell in [
                (handle, port ^ 1),
                (handle, port ^ 0x40000000),
                (0, port),
            ]:
                with (
                    self.subTest(path=path, port=cell),
                    self.assertRaisesRegex(ValueError, "port"),
                ):
                    changed = deepcopy(self.nodes)
                    changed[cpu]["sound-dai"] = pack(">II", ph, cell)
                    check_tree(changed)

    def test_incomplete_or_swapped_dependencies_fail(self):
        for prop, value in [
            ("mboxes", self.nodes[AOC]["mboxes"][:-8]),
            ("sensor-1v8-supply", self.nodes[AOC]["sensor-3v3-supply"]),
            ("google,gsa", self.nodes[AOC]["google,sysmmu"]),
            ("google,board-id", pack(">I", 0x40406)),
        ]:
            with self.subTest(prop=prop), self.assertRaises(ValueError):
                changed = deepcopy(self.nodes)
                changed[AOC][prop] = value
                check_tree(changed)

    def test_extra_link_codec_or_amplifier_fails(self):
        for path in [
            CARD + "/playback",
            next(iter(LINKS)) + "/codec",
            "/spi/amplifier@0",
        ]:
            with self.subTest(path=path), self.assertRaises(ValueError):
                check_tree({**self.nodes, path: {}})

    def test_stock_pair_when_available(self):
        files = sorted(
            (Path(__file__).resolve().parents[2] / "stock").glob("full-base-*.dtb")
        )
        if not files:
            self.skipTest("owner-derived stock metadata absent")
        self.assertEqual(len(files), 4)
        for filename in files:
            stock = tree(filename)
            for path, (_, port) in LINKS.items():
                name = self.nodes[path]["link-name"]
                matches = [p for p, n in stock.items() if n.get("stream-name") == name]
                self.assertEqual(len(matches), 1)
                link = matches[0]
                self.assertEqual(nums(stock[link]["id"]), (port,))
                self.assertEqual(nums(stock[link + "/cpu"]["sound-dai"])[1:], (port,))
