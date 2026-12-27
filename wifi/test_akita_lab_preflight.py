import subprocess
import tempfile
import unittest
from pathlib import Path

import akita_lab_preflight as preflight


class FdtFixtureRunner:
    def __init__(self, *, board="google,zuma-akita", wifi_id="pci14e4,4449"):
        self.calls = []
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
            return subprocess.CompletedProcess(args, 0, stdout="status aspm-no-l0s aspm-no-l1")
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
        for name in [*(f"brcm/{x}" for x in preflight.FIRMWARE_FILES), preflight.BT_FIRMWARE_FILE]:
            path = firmware / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"opaque fixture")
        return firmware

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
