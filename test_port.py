from stock import STOCK
import unittest
from copy import deepcopy
from struct import pack
from check import AOC, MODEM, OFF, OUT, build, check, tree, nums, refs
from fetch import ROOT


class OfflineTests(unittest.TestCase):
    def test_candidate_disabled(self):
        build()
        candidate = tree(OUT / "study.dtb")
        for path in OFF:
            self.assertEqual(candidate[path]["status"], b"disabled\0")
        self.assertEqual(sum("link-name" in node for node in candidate.values()), 54)


class PortTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        build()
        if not (STOCK / "full-base-6436864.dtb").exists():
            raise unittest.SkipTest(
                "Run stock.py with the matching factory image for stock comparisons"
            )
        cls.stock = tree(STOCK / "full-base-6436864.dtb")
        cls.original = tree(OUT / "study.dtb")

    def setUp(self):
        self.nodes = deepcopy(self.original)

    def test_all_four(self):
        files = sorted(STOCK.glob("full-base-*.dtb"))
        self.assertEqual(len(files), 4)
        for f in files:
            check(self.nodes, tree(f))

    def test_fail_closed(self):
        for path in OFF:
            with self.subTest(path=path):
                candidate = deepcopy(self.original)
                candidate[path]["status"] = b"okay\0"
                with self.assertRaisesRegex(ValueError, "disabled"):
                    check(candidate, self.stock)

    def test_bad_audio_id(self):
        self.nodes[AOC]["google,board-id"] = pack(">I", 0x40406)
        with self.assertRaisesRegex(ValueError, "board-id"):
            check(self.nodes, self.stock)

    def test_wrong_control_pin(self):
        self.nodes[MODEM]["cp2ap-phone-active-gpios"] = self.nodes[MODEM][
            "cp2ap-wakeup-gpios"
        ]
        with self.assertRaisesRegex(ValueError, "pin map"):
            check(self.nodes, self.stock)

    def test_bad_voice_link(self):
        self.nodes["/sound-aoc/be-incall-rx-dai-link/cpu"]["sound-dai"] = self.nodes[
            "/sound-aoc/be-incall-tx-dai-link/cpu"
        ]["sound-dai"]
        with self.assertRaisesRegex(ValueError, "INCALL_RX"):
            check(self.nodes, self.stock)

    def test_voice_endpoints(self):
        import re

        driver = (ROOT / "drivers/soc/google/aoc/alsa/aoc_alsa_card.c").read_text()
        self.assertIn('"google,zuma-aoc-sound"', driver)
        self.assertEqual(
            set(re.findall(r'\{ (AOC_PORT_\w+), "([^"]+)", AOC_FE_VOICE \}', driver)),
            {
                ("AOC_PORT_EP5_PLAYBACK", "audio_playback4"),
                ("AOC_PORT_EP4_CAPTURE", "audio_capture3"),
            },
        )
        for port in [
            "INTERNAL_MIC_TX",
            "INCALL_RX",
            "INCALL_TX",
            "TDM_0_RX",
            "TDM_0_TX",
        ]:
            self.assertIn("MK_BE_RES_ITEM(" + port + ",", driver)
            self.assertIn(
                "AOC_PORT_" + port + ">;", (OUT / "akita-sound.dtsi").read_text()
            )
        for file in STOCK.glob("full-base-*.dtb"):
            stock = tree(file)
            for label in ("fe_ep5_rx", "fe_ep4_tx"):
                prefix = "/sound-aoc/dai_link/" + label + "/platform/"
                roles = [
                    refs(stock)[nums(n["of_drv"])[0]]
                    for p, n in stock.items()
                    if p.startswith(prefix) and "of_drv" in n
                ]
                self.assertEqual(roles, ["/aoc_voice_drv"])


if __name__ == "__main__":
    unittest.main()
