from contextlib import redirect_stderr, redirect_stdout
import io
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import akita_lab_preflight as preflight
from akita_wifi import FIRMWARE_FILES
from stage_bluetooth import DESTINATION as BT_FIRMWARE_FILE


class FdtFixtureRunner:
    def __init__(self, *, board="google,zuma-akita", wifi_id="pci14e4,4449"):
        self.calls = []
        self.bridge = "status aspm-no-l0s aspm-no-l1"
        self.strings = {
            ("/", "compatible"): f"{board} google,zuma",
            (preflight.PCIE_NODE, "compatible"): "google,zuma-pcie",
            (preflight.PCIE_NODE, "status"): "okay",
            (preflight.WIFI_NODE, "compatible"): wifi_id,
            (preflight.WIFI_NODE, "brcm,board-type"): "google,zuma-akita",
            (preflight.UART_NODE, "compatible"): "google,zuma-uart google,gs101-uart",
            (preflight.UART_NODE, "status"): "okay",
            (preflight.BT_NODE, "compatible"): "brcm,bcm4383-bt",
            (preflight.PHY_NODE, "compatible"): "google,zuma-pcie-phy",
        }
        self.hex = {
            (preflight.PCIE_NODE, "num-lanes"): "1",
            (preflight.PCIE_NODE, "max-link-speed"): "2",
            (preflight.WIFI_NODE, "memory-region"): "43",
            (preflight.DMA_NODE, "phandle"): "43",
            (preflight.DMA_NODE, "size"): "1000000",
            (preflight.DMA_NODE, "alloc-ranges"): "0 80000000 80000000",
            (preflight.BT_NODE, "max-speed"): "2dc6c0",
        }

    def __call__(self, args, **kwargs):
        args = list(args)
        self.calls.append(args)
        if args[1] == "-p":
            return subprocess.CompletedProcess(args, 0, stdout=self.bridge)
        _flag, _type_flag, kind, _dtb, node, prop = args
        table = self.strings if kind == "s" else self.hex
        value = table.get((node, prop))
        if value is None:
            return subprocess.CompletedProcess(args, 1, stdout="")
        return subprocess.CompletedProcess(args, 0, stdout=f"{value}\n")


class AkitaLabPreflightTests(unittest.TestCase):
    def make_config(self, root: Path, *, rfcomm="n", pcie="m") -> Path:
        values = dict(preflight.WIFI_CONFIG)
        values.update(preflight.BT_CONFIG)
        values["CONFIG_PCIE_GS201"] = pcie
        values["CONFIG_BT_RFCOMM"] = rfcomm
        path = root / "config"
        lines = [f"{name}={value}" for name, value in sorted(values.items())]
        path.write_text("\n".join(lines) + "\n")
        return path

    def make_package(self, root: Path) -> Path:
        package = root / "package"
        files = {
            "version": "0.1.15\n",
            "vendor/NetworkManager/conf.d/10-omamobile-usb.conf": "[keyfile]\nunmanaged-devices=interface-name:usb0\n",
            "vendor/NetworkManager/conf.d/zz-omamobile-wifi-powersave.conf": "[connection]\nwifi.powersave=3\n",
            "bin/omamobile-bt-addr": "helper fixture\n",
            "vendor/udev/rules.d/80-omamobile-bt-addr.rules": "rule fixture\n",
            "vendor/systemd/system/omamobile-bt-addr@.service": "service fixture\n",
        }
        for relative, text in files.items():
            path = package / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        return package

    def make_firmware(self, root: Path) -> Path:
        firmware = root / "firmware"
        for name in [*(f"brcm/{x}" for x in FIRMWARE_FILES), BT_FIRMWARE_FILE]:
            path = firmware / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"opaque fixture")
        return firmware

    def wifi_dtb(self, runner):
        output = io.StringIO()
        with patch.object(preflight.subprocess, "run", runner), redirect_stdout(output):
            result = preflight.main(["--wifi-dtb-only", "--dtb", "fixture.dtb", "--fdtget", "fake-fdtget"])
        return result, output.getvalue()

    def test_wifi_only_skips_bluetooth_queries_and_keeps_the_same_phy_checks(self):
        runner = FdtFixtureRunner()
        del runner.strings[preflight.BT_NODE, "compatible"]
        result, output = self.wifi_dtb(runner)
        self.assertEqual(result, 0, output)
        self.assertIn("Zuma PCIe PHY", output)
        self.assertIn("Wi-Fi restricted DMA pool", output)
        for name in ("Bluetooth", "Kconfig", "firmware", "package"):
            self.assertNotIn(name, output)
        self.assertTrue(all(args[0] == "fake-fdtget" and preflight.UART_NODE not in " ".join(args)
                            for args in runner.calls))
        with tempfile.TemporaryDirectory() as temporary:
            full = preflight.preflight(self.make_config(Path(temporary)), Path("fixture.dtb"), runner=runner)
        self.assertEqual([item.area for item in full if item.status == "FAIL"], ["Bluetooth controller"])

    def test_wifi_only_rejects_incompatible_pcie_endpoint_dma_or_phy(self):
        for node, prop, value, area in (
            ("/", "compatible", "google,zuma-husky", "DT root"),
            (preflight.PCIE_NODE, "status", "disabled", "Wi-Fi PCI host status"),
            (preflight.PCIE_NODE, "max-link-speed", "1", "Wi-Fi PCI generation"),
            (preflight.PCIE_NODE, "num-lanes", "2", "Wi-Fi PCI lanes"),
            (preflight.WIFI_NODE, "compatible", "pci14e4,0000", "Wi-Fi device"),
            (preflight.WIFI_NODE, "brcm,board-type", "google,zuma-husky", "Wi-Fi board type"),
            (preflight.WIFI_NODE, "memory-region", "44", "Wi-Fi restricted DMA pool"),
            (preflight.DMA_NODE, "size", "2000000", "Wi-Fi restricted DMA pool"),
            (preflight.DMA_NODE, "alloc-ranges", "0 80000000 80000001", "Wi-Fi restricted DMA pool"),
            (preflight.PHY_NODE, "compatible", None, "Zuma PCIe PHY"),
        ):
            with self.subTest(node=node, prop=prop):
                runner = FdtFixtureRunner()
                table = runner.strings if (node, prop) in runner.strings else runner.hex
                table[node, prop] = value
                result, output = self.wifi_dtb(runner)
                self.assertEqual(result, 1)
                self.assertIn("FAIL  " + area, output)
        runner = FdtFixtureRunner()
        runner.bridge = "status aspm-no-l0s"
        result, output = self.wifi_dtb(runner)
        self.assertEqual(result, 1)
        self.assertIn("FAIL  Wi-Fi ASPM", output)

    def test_wifi_only_cannot_silently_skip_full_preflight_inputs(self):
        for option in ("--config", "--package-root", "--firmware-root"):
            with self.subTest(option=option), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
                preflight.main(["--wifi-dtb-only", "--dtb", "fixture.dtb", option, "unused"])
            self.assertEqual(error.exception.code, 2)

    def test_exact_lab2_shape_passes_static_checks_and_reports_package_gate(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            config = self.make_config(root)
            package = self.make_package(root)
            firmware = self.make_firmware(root)
            runner = FdtFixtureRunner()
            findings = preflight.preflight(
                config,
                root / "zuma-akita.dtb",
                fdtget="fixture-fdtget",
                package_root=package,
                firmware_roots=[firmware],
                runner=runner,
            )
            self.assertFalse(any(item.status == "FAIL" for item in findings))
            by_area = {item.area: item for item in findings}
            self.assertEqual(by_area["Wi-Fi Kconfig"].status, "PASS")
            self.assertEqual(by_area["Wi-Fi restricted DMA pool"].status, "PASS")
            self.assertEqual(by_area["Owner firmware files"].status, "PASS")
            self.assertEqual(by_area["Akita Wi-Fi module gate"].status, "WARN")
            self.assertEqual(by_area["Akita USB NetworkManager guard"].status, "PASS")
            self.assertEqual(by_area["Bluetooth Kconfig"].status, "PASS")
            self.assertEqual(by_area["Bluetooth HFP support"].status, "NOTE")
            self.assertTrue(runner.calls)

    def test_mismatched_board_and_missing_host_module_are_failures(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            config = self.make_config(root, pcie="n")
            runner = FdtFixtureRunner(board="google,zuma-husky")
            findings = preflight.preflight(
                config,
                root / "not-akita.dtb",
                fdtget="fixture-fdtget",
                runner=runner,
            )
            by_area = {item.area: item for item in findings}
            self.assertEqual(by_area["Wi-Fi Kconfig"].status, "FAIL")
            self.assertEqual(by_area["DT root"].status, "FAIL")

    def test_preflight_never_prints_network_identity_or_reads_profiles(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            config = self.make_config(root)
            runner = FdtFixtureRunner()
            findings = preflight.preflight(
                config,
                root / "zuma-akita.dtb",
                fdtget="fixture-fdtget",
                runner=runner,
            )
            report = "\n".join(f"{f.area} {f.detail}" for f in findings)
            self.assertNotIn("SSID", report)
            self.assertNotIn("BSSID", report)
            self.assertNotIn("MAC", report)
            self.assertFalse(any("NetworkManager" in " ".join(args) for args in runner.calls))


if __name__ == "__main__":
    unittest.main()
