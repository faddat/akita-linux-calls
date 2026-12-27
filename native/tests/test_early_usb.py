#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Synthetic tests for native.check_early_usb; no device or project inputs."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from native import check_early_usb as checker


CONFIG = "\n".join(
    f"CONFIG_{name}=y" for name in checker.BUILTIN_CONFIG
) + "\n# CONFIG_SCSI_UFSHCD is not set\n"
MODULES = "\n".join(checker.BUILTIN_OBJECTS) + "\n"
MODINFO = "\0".join(checker.OF_ALIASES) + "\0"


def dts(*, mode: str = "peripheral", usb_phy: str = "usb32drd", root_compatible: str = '"google,zuma-akita", "google,zuma"') -> str:
    phy_ref = "<&usbdrd 0>" if usb_phy == "usb32drd" else "<&eusb2>"
    return f'''/dts-v1/;
/ {{
    compatible = {root_compatible};
    #address-cells = <2>;
    #size-cells = <2>;
    usbclk: clock-usb-stub {{
        compatible = "fixed-clock";
        #clock-cells = <0>;
        clock-frequency = <0x124f800>;
        phandle = <0x30>;
    }};
    chosen {{ bootargs = "console=tty0 rdinit=/init"; }};
    soc@0 {{
        #address-cells = <2>;
        #size-cells = <2>;
        ranges;
        pmu: system-controller@15460000 {{
            compatible = "google,zuma-pmu";
            #clock-cells = <1>;
            phandle = <0x1c>;
        }};
        eusb2: phy@11110000 {{
            compatible = "google,zuma-eusb2-phy", "samsung,exynos2200-eusb2-phy";
            #phy-cells = <0>;
            clocks = <&usbclk &usbclk &usbclk>;
            clock-names = "ref", "bus", "ctrl";
            status = "okay";
            phandle = <0x31>;
        }};
        usbdrd: phy@11100000 {{
            compatible = "google,zuma-usb32drd-phy";
            #phy-cells = <1>;
            phys = <&eusb2>;
            phy-names = "hs";
            clocks = <&usbclk>;
            clock-names = "phy";
            samsung,pmu-syscon = <&pmu>;
            status = "okay";
            phandle = <0x3a>;
        }};
        usb@11210000 {{
            compatible = "snps,dwc3";
            reg = <0x0 0x11210000 0x0 0x10000>;
            phys = {phy_ref};
            phy-names = "usb2-phy";
            dr_mode = "{mode}";
            maximum-speed = "high-speed";
            status = "okay";
        }};
    }};
}};
'''


@unittest.skipUnless(shutil.which("dtc") and shutil.which("fdtget"), "dtc and fdtget are required")
class EarlyUSBTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="early-usb-check-")
        self.root = Path(self.temporary.name)
        self.output = self.root / "kernel-out"
        self.output.mkdir(mode=0o700)
        dtb = self.output / checker.DEFAULT_DTB
        dtb.parent.mkdir(parents=True)
        (self.output / ".config").write_text(CONFIG, encoding="ascii")
        (self.output / "modules.builtin").write_text(MODULES, encoding="ascii")
        (self.output / "modules.builtin.modinfo").write_bytes(MODINFO.encode("ascii"))
        release = self.output / "include/config/kernel.release"
        release.parent.mkdir(parents=True)
        release.write_text("7.3.0-test-akita\n", encoding="ascii")
        self.write_dtb(dts())

    def tearDown(self):
        self.temporary.cleanup()

    def write_dtb(self, source: str):
        source_path = self.root / "fixture.dts"
        source_path.write_text(source, encoding="ascii")
        result = subprocess.run(
            ["dtc", "-q", "-I", "dts", "-O", "dtb", "-o", str(self.output / checker.DEFAULT_DTB), str(source_path)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_valid_builtin_usb_path_and_suppliers(self):
        result = checker.verify_early_usb(self.output)
        self.assertEqual(result["release"], "7.3.0-test-akita")
        self.assertEqual(result["mode"], "peripheral")
        self.assertEqual(result["suppliers"]["usb32drd_phy"], "/soc@0/phy@11100000")

    def test_modular_or_missing_ncm_config_is_rejected(self):
        config = self.output / ".config"
        config.write_text(CONFIG.replace("CONFIG_USB_CONFIGFS_NCM=y", "CONFIG_USB_CONFIGFS_NCM=m"), encoding="ascii")
        with self.assertRaises(checker.EarlyUSBError):
            checker.verify_early_usb(self.output)

    def test_missing_builtin_object_is_rejected(self):
        modules = self.output / "modules.builtin"
        modules.write_text(MODULES.replace("kernel/drivers/usb/gadget/function/usb_f_ncm.ko\n", ""), encoding="ascii")
        with self.assertRaises(checker.EarlyUSBError):
            checker.verify_early_usb(self.output)

    def test_missing_builtin_of_alias_is_rejected(self):
        info = self.output / "modules.builtin.modinfo"
        info.write_bytes("\0".join(alias for alias in checker.OF_ALIASES if "usb32drd" not in alias).encode("ascii"))
        with self.assertRaises(checker.EarlyUSBError):
            checker.verify_early_usb(self.output)

    def test_nonperipheral_dwc3_is_rejected(self):
        self.write_dtb(dts(mode="otg"))
        with self.assertRaises(checker.EarlyUSBError):
            checker.verify_early_usb(self.output)

    def test_wrong_usb_phy_link_is_rejected(self):
        self.write_dtb(dts(usb_phy="eusb2"))
        with self.assertRaises(checker.EarlyUSBError):
            checker.verify_early_usb(self.output)

    def test_wrong_board_compatible_is_rejected(self):
        self.write_dtb(dts(root_compatible='"google,zuma-other", "google,zuma"'))
        with self.assertRaises(checker.EarlyUSBError):
            checker.verify_early_usb(self.output)

    def test_builtin_ufs_storage_driver_is_rejected_for_ram_init_guard(self):
        config = self.output / ".config"
        config.write_text(CONFIG.replace("# CONFIG_SCSI_UFSHCD is not set", "CONFIG_SCSI_UFSHCD=y"), encoding="ascii")
        with self.assertRaises(checker.EarlyUSBError):
            checker.verify_early_usb(self.output)

    def test_external_dtb_is_rejected(self):
        outside = self.root / "outside.dtb"
        outside.write_bytes((self.output / checker.DEFAULT_DTB).read_bytes())
        with self.assertRaises(checker.EarlyUSBError):
            checker.verify_early_usb(self.output, outside)


if __name__ == "__main__":
    unittest.main(verbosity=2)
