# SPDX-License-Identifier: GPL-2.0-only
"""Exercise just the compact assembler's kernel guards on synthetic configs."""
from pathlib import Path
import subprocess
import tempfile
import unittest


ASSEMBLE = (Path(__file__).resolve().parents[1] / "compact/assemble.sh").read_text()
GUARDS = ASSEMBLE[ASSEMBLE.index("for item in SCSI_UFSHCD"):ASSEMBLE.index('mkdir -m 700 -- "$out"')]
BASE = """# CONFIG_SCSI_UFSHCD is not set
# CONFIG_PCIE_GS201_CP is not set
CONFIG_RD_LZ4=y
CONFIG_BLK_DEV_LOOP=y
CONFIG_SQUASHFS=y
CONFIG_SQUASHFS_XZ=y
CONFIG_OVERLAY_FS=y
"""
USB = "CONFIG_USB_CONFIGFS=y\nCONFIG_USB_CONFIGFS_NCM=y\n"
WIRELESS = """# CONFIG_PHY_SAMSUNG_UFS is not set
CONFIG_IKCONFIG=y
CONFIG_IKCONFIG_PROC=y
CONFIG_CFG80211_REQUIRE_SIGNED_REGDB=y
CONFIG_CFG80211_USE_KERNEL_REGDB_KEYS=y
CONFIG_BRCMFMAC_PCIE=y
CONFIG_RFKILL=m
CONFIG_CFG80211=m
CONFIG_PHY_ZUMA_PCIE=m
CONFIG_PCIE_GS201=m
CONFIG_BRCMUTIL=m
CONFIG_BRCMFMAC=m
"""
FULL = BASE + USB + WIRELESS


def check(config, *, usb="no", wifi="yes", dt_status=0):
    stubs = """
fail() { echo "$1" >&2; exit 1; }
python3() { echo "$*"; return "$dt_status"; }
"""
    with tempfile.TemporaryDirectory() as directory:
        Path(directory, ".config").write_text(config)
        return subprocess.run(
            ["/bin/bash", "--noprofile", "--norc", "-eu", "-s"],
            input=stubs + GUARDS,
            cwd=directory, timeout=5, text=True, capture_output=True,
            env={"LC_ALL": "C", "PATH": "/usr/bin:/bin", "config": ".config", "usb": usb, "wifi": wifi,
                 "src": "/fixture/native/compact", "dtb": "fixture.dtb", "dt_status": str(dt_status)},
        )


class CompactKernelGuards(unittest.TestCase):
    def test_optional_wifi_and_usb_profiles(self):
        for config, usb, wifi in ((BASE, "no", "no"), (BASE + USB, "yes", "no"),
                                  (FULL, "no", "yes"), (FULL, "yes", "yes")):
            with self.subTest(usb=usb, wifi=wifi):
                result = check(config, usb=usb, wifi=wifi)
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_wifi_only_still_needs_proc_config_ncm_and_wireless_settings(self):
        for option in ("IKCONFIG", "IKCONFIG_PROC", "USB_CONFIGFS_NCM", "CFG80211_REQUIRE_SIGNED_REGDB",
                       "CFG80211_USE_KERNEL_REGDB_KEYS", "BRCMFMAC_PCIE"):
            with self.subTest(option=option):
                result = check(FULL.replace(f"CONFIG_{option}=y", f"CONFIG_{option}=m"))
                self.assertEqual(result.returncode, 1)
                self.assertIn(f"Missing built-in {option}.", result.stderr)
        self.assertEqual(check(FULL.replace("CONFIG_BRCMFMAC=m", "CONFIG_BRCMFMAC=y")).returncode, 1)

    def test_failed_dtb_preflight_blocks_only_wifi_assembly(self):
        for usb in ("no", "yes"):
            with self.subTest(usb=usb):
                result = check(FULL, usb=usb, dt_status=1)
                self.assertEqual(result.returncode, 1)
                self.assertEqual(result.stdout.splitlines(), [
                    "-IB /fixture/native/compact/../../wifi/akita_lab_preflight.py --wifi-dtb-only --dtb fixture.dtb"
                ])
                self.assertIn("Unexpected Akita Wi-Fi device tree", result.stderr)
                other = check(FULL, usb=usb, wifi="no", dt_status=1)
                self.assertEqual((other.returncode, other.stdout), (0, ""))

    def test_wifi_rejects_missing_ufs_phy_guard_and_conflicting_options(self):
        self.assertEqual(check(FULL.replace("# CONFIG_PHY_SAMSUNG_UFS is not set", "")).returncode, 1)
        for setting in ("SCSI_UFSHCD=y", "SCSI_UFS_EXYNOS=m", "PHY_SAMSUNG_UFS=m",
                        "PCIE_GS201_CP=y", "EXYNOS_MODEM_IF=n"):
            with self.subTest(setting=setting):
                self.assertEqual(check(FULL + f"CONFIG_{setting}\n").returncode, 1)


if __name__ == "__main__":
    unittest.main()
