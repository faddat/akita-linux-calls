import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import akita_wifi


class FakeRunner:
    def __init__(self, add_result=0):
        self.calls = []
        self.add_result = add_result

    def __call__(self, args, **kwargs):
        self.calls.append((list(args), kwargs))
        if args[:3] == ["systemctl", "is-active", "--quiet"]:
            return subprocess.CompletedProcess(args, 0)
        if args[:3] == ["systemctl", "is-enabled", "NetworkManager"]:
            return subprocess.CompletedProcess(args, 1, stdout="masked\n")
        if args[:3] == ["nmcli", "-g", "GENERAL.STATE"]:
            return subprocess.CompletedProcess(args, 0, stdout="30 (disconnected)\n")
        if args[:3] == ["nmcli", "connection", "add"]:
            return subprocess.CompletedProcess(args, self.add_result)
        return subprocess.CompletedProcess(args, 0)


class AkitaWifiTests(unittest.TestCase):
    def make_sysfs(self, root: Path, *, board=True, driver=True, interface="wlan0") -> Path:
        sysroot = root / "sys"
        dt = sysroot / "firmware/devicetree/base"
        dt.mkdir(parents=True)
        if board:
            (dt / "compatible").write_bytes(b"google,zuma-akita\0google,zuma\0")
        else:
            (dt / "compatible").write_bytes(b"google,zuma-husky\0google,zuma\0")
        pci = sysroot / "bus/pci/devices/0000:01:00.0"
        pci.mkdir(parents=True)
        (pci / "vendor").write_text("0x14e4\n")
        (pci / "device").write_text("0x4449\n")
        if driver:
            drivers = sysroot / "bus/pci/drivers/brcmfmac"
            drivers.mkdir(parents=True)
            (pci / "driver").symlink_to(drivers)
        if interface is not None:
            (pci / "net").mkdir()
            (pci / "net" / interface).mkdir()
        return sysroot

    def make_firmware(self, root: Path):
        firmware = root / "firmware"
        firmware.mkdir()
        for name in akita_wifi.FIRMWARE_FILES:
            (firmware / name).write_bytes(b"fixture")
        return (firmware,)

    def test_inspection_is_scoped_to_akita_bcm4383_and_redacts_names(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            sysroot = self.make_sysfs(root)
            firmware = self.make_firmware(root)
            runner = FakeRunner()
            state = akita_wifi.inspect(sysroot, firmware, runner)
            report = akita_wifi.render_status(state)
            self.assertTrue(state.ready)
            self.assertIn("brcmfmac binding: brcmfmac", report)
            self.assertIn("Wi-Fi network interface: present (wlan0)", report)
            self.assertNotIn("SSID", report)
            self.assertNotIn("BSSID", report)
            self.assertNotIn("02:00:00:00:00:01", report)
            self.assertIn("usb0, eth0, eth1: untouched", report)
            nm_calls = [args for args, _ in runner.calls if args and args[0] == "nmcli"]
            self.assertEqual(nm_calls, [["nmcli", "-g", "GENERAL.STATE", "device", "show", "wlan0"]])

    def test_wrong_board_or_missing_firmware_fails_readiness(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            sysroot = self.make_sysfs(root, board=False)
            firmware = self.make_firmware(root)
            state = akita_wifi.inspect(sysroot, firmware, FakeRunner())
            self.assertFalse(state.ready)
            self.assertFalse(state.board_ok)

            (firmware[0] / akita_wifi.FIRMWARE_FILES[-1]).unlink()
            (sysroot / "firmware/devicetree/base/compatible").write_bytes(
                b"google,zuma-akita\0google,zuma\0"
            )
            state = akita_wifi.inspect(sysroot, firmware, FakeRunner())
            self.assertFalse(state.ready)
            self.assertEqual(sum(state.firmware_present), 3)

    def test_manual_profile_is_ephemeral_scoped_and_never_contains_psk(self):
        state = akita_wifi.Readiness(
            board_ok=True,
            pci_found=True,
            driver="brcmfmac",
            interfaces=("wlan0",),
            firmware_present=(True, True, True, True),
            networkmanager="active",
            networkmanager_device="disconnected",
        )
        runner = FakeRunner()
        ssid = "quiet-fixture-network"
        with (
            patch.object(akita_wifi.sys, "stdin", SimpleNamespace(isatty=lambda: True)),
            patch.object(akita_wifi.sys, "stdout", SimpleNamespace(isatty=lambda: True)),
        ):
            akita_wifi.connect_once(ssid, state, runner)
        calls = [args for args, _ in runner.calls]
        add, up = calls
        self.assertIn("save", add)
        self.assertIn("no", add)
        self.assertIn("802-11-wireless-security.psk-flags", add)
        flag_index = add.index("802-11-wireless-security.psk-flags")
        self.assertEqual(add[flag_index + 1], "2")
        self.assertIn("ipv4.never-default", add)
        self.assertIn("yes", add)
        self.assertIn("ipv4.ignore-auto-dns", add)
        self.assertIn("ipv6.ignore-auto-dns", add)
        self.assertEqual(up[1], "--ask")
        self.assertEqual(up[-2:], ["ifname", "wlan0"])
        self.assertIn(ssid, add)
        self.assertFalse(any("password" in arg.lower() for arg in add + up))
        self.assertFalse(any(arg in akita_wifi.PROTECTED_INTERFACES for arg in add + up))

    def test_connect_refuses_unmanaged_wifi_or_protected_interface(self):
        base = dict(
            board_ok=True,
            pci_found=True,
            driver="brcmfmac",
            firmware_present=(True, True, True, True),
            networkmanager="active",
        )
        for interfaces, nm_device in ((("wlan0",), "unmanaged"), (("usb0",), "connected")):
            state = akita_wifi.Readiness(
                interfaces=interfaces,
                networkmanager_device=nm_device,
                **base,
            )
            runner = FakeRunner()
            with (
                patch.object(akita_wifi.sys, "stdin", SimpleNamespace(isatty=lambda: True)),
                patch.object(akita_wifi.sys, "stdout", SimpleNamespace(isatty=lambda: True)),
                self.assertRaises(RuntimeError),
            ):
                akita_wifi.connect_once("fixture", state, runner)
            self.assertEqual(runner.calls, [])


if __name__ == "__main__":
    unittest.main()
