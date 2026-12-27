# SPDX-License-Identifier: GPL-2.0-only
"""Synthetic sysfs and procfs. Never create or open real device nodes."""

from contextlib import redirect_stdout
from hashlib import sha256
from io import StringIO
import json
import os
from pathlib import Path
import re
from shutil import which
import stat
from struct import pack
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from audio.tools import capture_readiness as check


REPO = Path(__file__).resolve().parents[2]
PINNED = REPO / "upstream"
DRIVER = "drivers/soc/google/aoc/alsa/aoc_alsa_drv.c"
MACHINE = "drivers/soc/google/aoc/alsa/aoc_alsa_card.c"


def write(path, data):
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_bytes(data if isinstance(data, bytes) else data.encode())


def link(path, target):
    target.mkdir(exist_ok=True, parents=True)
    path.parent.mkdir(exist_ok=True, parents=True)
    path.symlink_to(target)


def tree_fixture(dt):
    write(dt / "compatible", b"google,zuma-akita\0google,zuma\0")
    card = dt / check.CARD
    write(card / "compatible", b"google,akita-aoc-sound\0google,zuma-aoc-sound\0")
    write(card / "model", b"google,akita-aoc-capture-snd-card\0")
    aoc = dt / check.AOC
    for name, (label, port) in check.LINKS.items():
        write(card / name / "link-name", label + "\0")
        write(card / name / "cpu/sound-dai", pack(">II", 1, port))
    write(dt / check.USI / "status", "disabled\0")
    write(dt / check.USI / "spi@111c0000/status", "disabled\0")
    write(aoc / "compatible", "google,zuma-aoc\0")
    write(aoc / "phandle", pack(">I", 1))
    write(aoc / "#sound-dai-cells", pack(">I", 1))
    write(aoc / "google,board-id", pack(">I", 0x40402))
    write(aoc / "google,board-rev", pack(">I", 0x10000))
    write(dt / "trusty/compatible", "android,trusty-smc-v1\0")
    write(dt / check.PMIC / "compatible", "samsung,s2mpg15-pmic\0")
    write(dt / check.PROVIDERS["google,gsa"] / "compatible", "google,zuma-gsa\0")
    write(
        dt / check.PROVIDERS["google,sysmmu"] / "compatible", "google,zuma-aoc-sysmmu\0"
    )
    for i, (prop, target) in enumerate(check.PROVIDERS.items(), 2):
        write(dt / target / "phandle", pack(">I", i))
        write(aoc / prop, pack(">I", i))
    channels = bytearray()
    for i, path in enumerate(check.MAILBOXES, 7):
        write(dt / path / "compatible", "google,zuma-aoc-mbox\0")
        write(dt / path / "phandle", pack(">I", i))
        write(dt / path / "#mbox-cells", pack(">I", 1))
        for channel in range(16):
            channels.extend(pack(">II", i, channel))
    write(aoc / "mboxes", bytes(channels))


class CaptureTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        sys = self.root / "sys"
        self.dt = sys / "firmware/devicetree/base"
        tree_fixture(self.dt)
        self.aoc = sys / "devices/platform/soc@0/154b0000.aoc"
        platform = sys / "bus/platform"
        link(platform / "devices/154b0000.aoc", self.aoc)
        link(self.aoc / "of_node", self.dt / check.AOC)
        link(self.aoc / "driver", platform / "drivers/aoc")
        for counter in ("restart_count", "coredump_count"):
            write(self.aoc / counter, "0\n")
        self.bus = sys / "bus/aoc"
        for name in check.SERVICES:
            link(self.bus / "devices" / name, self.aoc / name)
            link(self.aoc / name / "driver", self.bus / "drivers/aoc_alsa")
        # Unrelated services and a deliberately truncated summary are irrelevant.
        link(self.bus / "devices/extra", self.aoc / "extra")
        write(self.aoc / "services", "Services : 94\n")
        parent = sys / "devices/platform/sound-aoc-capture"
        self.sound = sys / "class/sound"
        self.card = parent / "sound/card3"
        link(self.sound / "card3", self.card)
        write(self.card / "id", "googleakitaaocc\n")
        link(self.card / "device", parent)
        link(parent / "of_node", self.dt / check.CARD)
        link(parent / "driver", platform / "drivers/google-aoc-snd-card")
        self.snd = self.root / "dev/snd"
        self.snd.mkdir(parents=True)
        self.nodes = {}
        for i, name in enumerate(("pcmC3D8c", "controlC3"), 20):
            link(self.sound / name, self.card / name)
            write(self.card / name / "dev", f"116:{i}\n")
            (self.snd / name).touch()
            self.nodes[self.snd / name] = SimpleNamespace(
                st_mode=stat.S_IFCHR, st_rdev=os.makedev(116, i)
            )
        mock = patch.object(check, "lstat", self.fake_node)
        mock.start()
        self.addCleanup(mock.stop)
        self.info = self.root / "proc/asound/card3/pcm8c/info"
        write(self.info, "card: 3\ndevice: 8\nstream: CAPTURE\nid: EP1 capture (*)\n")

    def fake_node(self, path):
        if not path.exists() or path not in self.nodes:
            raise FileNotFoundError
        return self.nodes[path]

    def assert_blocked(self, expected):
        report = check.inspect_tree(self.root)
        self.assertFalse(report["capture_layout_observed"])
        self.assertEqual(report["blocked_at"], expected)
        return report

    def test_observed_layout_without_device_or_service_reads(self):
        original = Path.open

        def guarded(path, mode="r", *args, **kwargs):
            self.assertTrue(path.is_relative_to(self.root))
            self.assertNotIn("dev", path.relative_to(self.root).parts[:1])
            self.assertNotIn(
                path.name, ("services", "firmware", "reset", "status_dump")
            )
            self.assertEqual(mode, "rb")
            return original(path, mode, *args, **kwargs)

        with patch.object(Path, "open", guarded):
            report = check.inspect_tree(self.root)
        self.assertTrue(report["capture_layout_observed"])
        self.assertEqual(report["audio_services_bound"], 32)
        for field in (
            "pcm_opened",
            "microphone_signal_verified",
            "speaker_safety_verified",
        ):
            self.assertFalse(report[field])

    def test_wrong_board_and_port(self):
        write(
            self.dt / check.CARD / "fe-ep1-tx-dai-link/cpu/sound-dai",
            pack(">II", 1, 0x40000003),
        )
        self.assert_blocked("capture_only_card")
        write(self.dt / "compatible", "google,zuma-husky\0google,zuma\0")
        self.assert_blocked("akita_board")

    def test_playback_links_and_speaker_dependency(self):
        (self.dt / check.USI / "spi@111c0000/amplifier@0").mkdir()
        self.assert_blocked("speaker_path_excluded")
        (self.dt / check.CARD / "extra-playback").mkdir()
        self.assert_blocked("capture_only_card")

    def test_disabled_and_incomplete_dependencies(self):
        write(self.dt / "trusty/status", "disabled\0")
        self.assert_blocked("device_tree_enabled")
        write(self.dt / check.AOC / "mboxes", bytes(96 * 4))
        self.assert_blocked("aoc_dependencies")

    def test_wrong_board_id_and_disabled_link(self):
        write(self.dt / check.AOC / "google,board-id", pack(">I", 0x40406))
        self.assert_blocked("aoc_dependencies")
        write(self.dt / check.CARD / "fe-ep1-tx-dai-link/status", "disabled\0")
        self.assert_blocked("capture_only_card")

    def test_wrong_platform_binding(self):
        parent = self.card.parent.parent
        (parent / "of_node").unlink()
        link(parent / "of_node", self.dt / "unrelated")
        self.assert_blocked("alsa_card_identity")
        (self.aoc / "driver").unlink()
        self.assert_blocked("aoc_binding")

    def test_wrong_service_driver_and_missing_output(self):
        driver = self.aoc / "audio_capture0/driver"
        driver.unlink()
        link(driver, self.bus / "drivers/aoc_char")
        self.assertEqual(
            self.assert_blocked("audio_service_bindings")["audio_services_bound"], 31
        )
        (self.bus / "devices/audio_output_control").unlink()
        self.assertEqual(
            self.assert_blocked("audio_service_bindings")["audio_services_bound"], 30
        )

    def test_fault_during_inventory(self):
        original = check._read
        counters = iter((b"0\n", b"1\n"))
        with patch.object(
            check,
            "_read",
            lambda p: next(counters) if p.name == "restart_count" else original(p),
        ):
            self.assert_blocked("aoc_fault_counters")
        write(self.aoc / "coredump_count", "1\n")
        self.assert_blocked("aoc_fault_counters")

    def test_alsa_card_collision_and_crossed_nodes(self):
        other = self.root / "sys/devices/platform/other/sound/card2"
        link(self.sound / "card2", other)
        write(other / "id", "googleakitaaocc\n")
        self.assert_blocked("alsa_card_identity")
        write(other / "id", "unrelated\n")
        (self.sound / "controlC3").unlink()
        link(self.sound / "controlC3", other / "controlC3")
        self.assert_blocked("pcm8_capture_only")

    def test_pcm_zero_extra_playback_or_missing_node(self):
        for name in ("pcmC3D0c", "pcmC3D5p"):
            with self.subTest(name=name):
                extra = self.sound / name
                extra.touch()
                self.assert_blocked("pcm8_capture_only")
                extra.unlink()
        (self.snd / "controlC3").unlink()
        self.assert_blocked("pcm8_capture_only")

    def test_wrong_device_number_or_type(self):
        node = self.nodes[self.snd / "pcmC3D8c"]
        node.st_mode = stat.S_IFREG
        self.assert_blocked("pcm8_capture_only")
        node.st_mode = stat.S_IFCHR
        node.st_rdev = os.makedev(116, 42)
        self.assert_blocked("pcm8_capture_only")

    def test_proc_identity_and_redacted_cli(self):
        for code in (0, 1):
            if code:
                write(
                    self.info,
                    "card: 3\ndevice: 8\nstream: CAPTURE\nid: private-test-name\n",
                )
                self.assert_blocked("ep1_stream_identity")
            stdout = StringIO()
            with (
                patch("sys.argv", ["check", "--root", str(self.root)]),
                redirect_stdout(stdout),
            ):
                self.assertEqual(check.main(), code)
            text = stdout.getvalue()
            self.assertEqual(json.loads(text)["capture_layout_observed"], code == 0)
            for private in (
                "private-test-name",
                "googleakitaaocc",
                str(self.root),
                "card3",
            ):
                self.assertNotIn(private, text)


class SourceTests(unittest.TestCase):
    def pinned_source(self, path):
        manifest = (REPO / "audio/capture/kernel-inputs.sha256").read_text()
        blob = (PINNED / path).read_bytes()
        self.assertIn(f"{sha256(blob).hexdigest()}  {path}", manifest.splitlines())
        return blob.decode()

    @unittest.skipUnless((PINNED / MACHINE).is_file(), "local pinned driver required")
    def test_machine_driver_dynamic_capture_identity(self):
        source = self.pinned_source(MACHINE)
        for expected in (
            '.name = "google-aoc-snd-card"',
            'snd_soc_of_parse_card_name(card, "model")',
            '{ AOC_PORT_EP1_CAPTURE, "audio_capture0", AOC_FE_PCM }',
            "link->stream_name = name;",
            "link->dynamic = fe->kind != AOC_FE_INCALL;",
            "alloc_aoc_audio_service(CMD_OUTPUT_CHANNEL",
        ):
            self.assertIn(expected, source)

    @unittest.skipUnless((PINNED / DRIVER).is_file(), "local pinned driver required")
    def test_services_match_pinned_build(self):
        source = self.pinned_source(DRIVER)
        table = source.split("audio_service_names[] = {")[1].split("NULL,")[0]
        # CONFIG_SOC_GS201=1, CONFIG_SOC_ZUMA unset in this build.
        selected = table.split("#if IS_ENABLED(CONFIG_SOC_ZUMA)")[0]
        self.assertEqual(tuple(re.findall(r'"([a-z0-9_]+)"', selected)), check.SERVICES)
        self.assertIn('#define AOC_ALSA_NAME "aoc_alsa"', source)

    @unittest.skipUnless(
        (PINNED / "arch/arm64/boot/dts/exynos/google/zuma-akita.dts").is_file()
        and which("clang")
        and which("dtc"),
        "local pinned DT, clang and dtc required",
    )
    def test_compiled_two_link_candidate_is_still_disabled(self):
        from audio.capture.contract import compile_candidate, check_tree

        nodes = compile_candidate()
        check_tree(nodes)
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            dt = root / "sys/firmware/devicetree/base"
            for name, values in nodes.items():
                if name and not name.startswith(
                    (
                        "/sound-aoc",
                        "/trusty",
                        "/firmware/power-management/pmic-2",
                        "/reserved-memory/aoc@",
                        "/soc@0/aoc@",
                        "/soc@0/gsa@",
                        "/soc@0/sysmmu@1909",
                        "/soc@0/mailbox@152",
                        "/soc@0/usi@111c",
                    )
                ):
                    continue
                for key, value in values.items():
                    write(dt / name.lstrip("/") / key, value)
            report = check.inspect_tree(root)
            self.assertEqual(report["blocked_at"], "device_tree_enabled")
            self.assertFalse(report["capture_layout_observed"])
