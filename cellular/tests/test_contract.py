# SPDX-License-Identifier: GPL-2.0-only
"""Only in-memory DT mutations and source fixtures. No CP, SIM or services."""

from pathlib import Path
from struct import pack
import tempfile
import unittest

from cellular.contract import (
    HOST,
    audit,
    check_packet_layout,
    check_sources,
    compare_noncoherent,
    endpoints,
)
from cellular.contract.upstream import DRIVERS, DTS, match_data, review
from tree import tree

DTB = Path(__file__).resolve().parents[2] / "out/study.dtb"
CONFIG = """CONFIG_PCIE_GS201_CP=m
CONFIG_PHY_ZUMA_PCIE=m
CONFIG_EXYNOS_MODEM_IF=m
CONFIG_SHM_IPC=m
CONFIG_SEC_MODEM_S5100=y
CONFIG_LINK_DEVICE_PCIE=y
CONFIG_CH_EXTENSION=y
CONFIG_CP_PKTPROC=y
CONFIG_CP_PKTPROC_UL=y
CONFIG_LINK_DEVICE_PCIE_IOCC=y
"""
IPC = "/cpif/iodevs/io_device_0"
DATA = "/cpif/iodevs/io_device_5"


def u32(value):
    return pack(">I", value)


class ExpansionTests(unittest.TestCase):
    def setUp(self):
        self.nodes = {
            IPC: {
                "iod,name": b"umts_ipc\0",
                "iod,ch": u32(245),
                "iod,attrs": u32(0x6000),
                "iod,ch_count": u32(2),
                "iod,format": u32(0),
                "iod,io_type": u32(1),
                "iod,link_type": u32(1),
            }
        }

    def test_multi_bit_controls_suffix_even_when_count_exists(self):
        self.assertEqual(
            endpoints(self.nodes), {"umts_ipc0": (245, 0, 1), "umts_ipc1": (246, 0, 1)}
        )
        self.nodes[IPC]["iod,attrs"] = u32(0x4000)
        self.assertEqual(endpoints(self.nodes), {"umts_ipc": (245, 0, 1)})

    def test_reject_collision_and_channel_wrap(self):
        self.nodes[DATA] = {**self.nodes[IPC], "iod,name": b"other\0", "iod,ch": u32(246)}
        with self.assertRaises(ValueError):
            endpoints(self.nodes)
        self.nodes[DATA]["iod,ch"] = u32(255)
        with self.assertRaises(ValueError):
            endpoints(self.nodes)

    def test_source_drift_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            host = root / "drivers/pci/controller/dwc/pcie-gs201-cp.c"
            host.parent.mkdir(parents=True)
            host.write_text("unreviewed implementation")
            with self.assertRaisesRegex(ValueError, "unreviewed source"):
                check_sources(root, root)


@unittest.skipUnless(DTB.is_file(), "Build the disabled study with python3 build.py first")
class CandidateTests(unittest.TestCase):
    def setUp(self):
        self.nodes = tree(DTB)

    def test_declared_paths_and_known_gaps(self):
        report = audit(self.nodes, CONFIG)
        self.assertEqual((report.ports, report.rmnet), (5, 30))
        self.assertEqual(len(endpoints(self.nodes)), 54)
        self.assertTrue(check_packet_layout(self.nodes))
        self.assertEqual(len(report.findings), 5)
        self.assertEqual(sum("zumapro" in x for x in report.findings), 2)
        self.assertEqual(sum("samsung,sysreg" in x for x in report.findings), 3)

    def test_noncoherent_comparison_is_in_memory_and_keeps_fallbacks(self):
        report = compare_noncoherent(self.nodes, CONFIG)
        self.assertEqual((report.ports, report.rmnet), (5, 30))
        self.assertEqual(len(report.findings), 2)
        self.assertTrue(all("fallback" in item for item in report.findings))
        self.assertEqual(self.nodes, tree(DTB))

    def test_noncoherent_comparison_refuses_changed_inputs(self):
        with self.assertRaises(ValueError):
            compare_noncoherent(self.nodes, CONFIG + "CONFIG_LINK_DEVICE_PCIE_IOMMU=y\n")
        for path, key in (
            (HOST, "status"),
            ("/cpif", "pktproc_dl_use_hw_iocc"),
            ("/cp-shmem/regions/ipc", "region,cached"),
        ):
            with self.subTest(path=path, key=key):
                nodes = tree(DTB)
                nodes[path][key] = u32(0)
                with self.assertRaises(ValueError):
                    compare_noncoherent(nodes, CONFIG)

    def test_visible_names_do_not_imply_working_channels(self):
        report = audit(self.nodes, CONFIG.replace("CH_EXTENSION=y", "CH_EXTENSION=n"))
        self.assertEqual(report.rmnet, 30)
        self.assertIn("CH_EXTENSION", " ".join(report.findings))
        self.nodes[DATA]["iod,io_type"] = u32(1)
        self.assertEqual(audit(self.nodes, CONFIG).rmnet, 0)

    def test_incorrect_sit_format_and_shortened_data_range(self):
        self.nodes[IPC]["iod,format"] = u32(1)
        self.nodes[DATA]["iod,ch_count"] = u32(8)
        report = audit(self.nodes, CONFIG)
        self.assertEqual((report.ports, report.rmnet), (3, 8))

    def test_ul_offsets_use_dl_origin_and_fit_their_own_reservation(self):
        for key, value in (
            ("info_rgn_offset", 0),
            ("buff_rgn_size", 0x370001),
            ("desc_rgn_offset", 0x1C00000),
        ):
            with self.subTest(key=key):
                nodes = tree(DTB)
                nodes["/cpif"]["pktproc_ul_" + key] = u32(value)
                self.assertFalse(check_packet_layout(nodes))

    def test_msi_remapping_is_detected(self):
        self.nodes[HOST]["memory-region"] = self.nodes[HOST]["phys"]
        self.assertFalse(check_packet_layout(self.nodes))

    def test_shared_memory_ownership_and_interrupt_map(self):
        for path, field, value in (
            ("/cp-shmem/regions/ipc", "region,rmem", u32(2)),
            ("/cp-shmem/regions/msi", "region,index", u32(3)),
            (HOST, "interrupt-names", b"ctrl\0msi0\0"),
            ("/cpif", "pktproc_dl_num_queue", u32(5)),
        ):
            with self.subTest(path=path, field=field):
                nodes = tree(DTB)
                nodes[path][field] = value
                self.assertFalse(check_packet_layout(nodes))

    def test_protocol_selection_is_checked_separately_from_names(self):
        self.nodes["/cpif"]["mif,protocol"] = u32(0)
        report = audit(self.nodes, CONFIG)
        self.assertEqual(report.ports, 5)
        self.assertIn("S5300 SIT", " ".join(report.findings))

    def test_cached_ul_inconsistent_even_with_hardware_flag_cleared(self):
        self.nodes["/cpif"]["pktproc_ul_use_hw_iocc"] = u32(0)
        self.assertIn("UL cached regions", " ".join(audit(self.nodes, CONFIG).findings))

    def test_missing_disable_guard_and_absent_cpif(self):
        del self.nodes[HOST]["status"]
        self.assertIn("explicitly disabled", " ".join(audit(self.nodes, CONFIG).findings))
        del self.nodes["/cpif"]
        report = audit(self.nodes, CONFIG)
        self.assertEqual((report.ports, report.rmnet), (0, 0))
        self.assertIn("absent modem tree", " ".join(report.findings))


class SourceReviewTests(unittest.TestCase):
    def fixture(self, root, *, data="candidate"):
        def write(name, text):
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)

        for _, suffix, driver, schema in DRIVERS:
            native = "google,zuma-pcie-" + suffix
            write(
                "drivers/" + driver,
                f"""
                static const struct of_device_id sample[] = {{
                    {{ .compatible = "fixture,fallback", .data = &shared }},
                    {{ .compatible = "{native}", .data = &{data} }},
                    {{ }}
                }};
                .of_match_table = sample,
            """,
            )
            write(
                "Documentation/devicetree/bindings/" + schema,
                f"properties:\n  compatible:\n    enum:\n      - {native}\n",
            )
        write(
            f"{DTS}/zuma.dtsi",
            'compatible = "google,zuma-pcie-cp";\ncompatible = "google,zuma-pcie-gen3x2-phy";',
        )
        write(
            f"{DTS}/zuma-akita.dts",
            'compatible = "samsung,s5300-modem";\n'
            'compatible = "samsung,exynos-cp";\n'
            'compatible = "samsung,exynos-cp-shmem";',
        )

    def test_source_review_distinguishes_new_entries_from_aliases(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.fixture(root)
            self.assertEqual(review(root), [])
            self.fixture(root, data="shared")
            self.assertEqual(sum("equivalence" in x for x in review(root)), 2)

    def test_no_false_positive_from_comments_or_binding_examples(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.fixture(root)
            (root / DTS / "zuma-akita.dts").write_text('/* compatible = "samsung,exynos-cp"; */')
            (root / "Documentation/devicetree/bindings" / DRIVERS[0][3]).write_text(
                "properties:\n  compatible:\n    enum:\n      - fixture,other\n"
                'examples:\n  - compatible = "google,zuma-pcie-cp";\n'
            )
            findings = review(root)
            self.assertEqual(len(findings), 4)
            self.assertTrue(any("host binding" in item for item in findings))

    def test_one_lane_wifi_and_unregistered_table_are_not_modem_matches(self):
        source = """
            static const struct of_device_id old[] = {
                { .compatible = "google,zuma-pcie-gen3x2-phy", .data = &candidate },
            };
            static const struct of_device_id current[] = {
                /* { .compatible = "google,zuma-pcie-gen3x2-phy", .data = &other }, */
                { .compatible = "google,zuma-pcie-phy", .data = &wifi },
            };
            .of_match_table = current,
        """
        self.assertEqual(match_data(source), {"google,zuma-pcie-phy": "wifi"})
