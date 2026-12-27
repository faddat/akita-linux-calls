import tempfile
import unittest
from pathlib import Path

from cellular.validate_policy_source import audit


def make_package(root: Path, *, package="omamobile-device-akita", codename="akita",
                 provides=("omamobile-modem-policy", "omamobile-sitd-policy"),
                 modem_text="[Unit]\nConditionPathExists=/usr/share/omamobile/device-akita/version\n",
                 sitd_text="[Unit]\nRequisite=omamobile-akita-modem.service\n",
                 modem_link=False):
    root.mkdir(parents=True, exist_ok=True)
    (root / "PKGBUILD").write_text(
        f"pkgname={package}\nprovides=({' '.join(provides)})\n"
    )
    (root / "device.conf").write_text(f"CODENAME={codename}\n")
    modem = root / "vendor/systemd/system/omamobile-akita-modem.service.d/10-device.conf"
    modem.parent.mkdir(parents=True, exist_ok=True)
    modem.write_text(modem_text)
    sitd = root / "vendor/systemd/system/omamobile-sitd.service.d/10-device.conf"
    sitd.parent.mkdir(parents=True, exist_ok=True)
    sitd.write_text(sitd_text)
    if modem_link:
        wants = root / "vendor/systemd/system/multi-user.target.wants"
        wants.mkdir(parents=True)
        (root / "vendor/systemd/system/omamobile-modem-boot.target").write_text(
            "[Unit]\nDescription=fixture only\n"
        )
        (wants / "omamobile-modem-boot.target").symlink_to("../omamobile-modem-boot.target")
    return root


class PolicySourceTests(unittest.TestCase):
    def test_current_akita_package_lacks_both_policy_contracts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_package(
                Path(tmp), provides=("omamobile-device",), modem_text="", sitd_text=""
            )
            result = audit(root)
        self.assertFalse(result.static_contract_present)
        self.assertTrue(any("does not provide" in x for x in result.blockers))
        self.assertTrue(any("no modem-specific" in x for x in result.blockers))
        self.assertTrue(any("no SITD-specific" in x for x in result.blockers))

    def test_prior_board_provider_is_not_akita_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_package(
                Path(tmp), package="omamobile-device-tegu", codename="tegu",
                modem_text="[Unit]\nConditionPathExists=!/usr/share/omamobile/device-tegu/version\n",
            )
            result = audit(root)
        self.assertFalse(result.static_contract_present)
        self.assertTrue(any("expected omamobile-device-akita" in x for x in result.blockers))
        self.assertTrue(any("expected akita" in x for x in result.blockers))
        self.assertTrue(any("prior-board" in x for x in result.blockers))

    def test_placeholder_payload_is_not_policy_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_package(
                Path(tmp), modem_text="# TODO: placeholder, not implemented\n",
                sitd_text="# stub only\n",
            )
            result = audit(root)
        self.assertFalse(result.static_contract_present)
        self.assertTrue(any("placeholder marker" in x for x in result.blockers))

    def test_noop_unit_cannot_satisfy_policy_payload(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_package(
                Path(tmp), modem_text="[Service]\nExecStart=/usr/bin/true\n",
                sitd_text="[Service]\nExecStart=/usr/bin/true\n",
            )
            result = audit(root)
        self.assertFalse(result.static_contract_present)
        self.assertEqual(sum("placeholder marker" in x for x in result.blockers), 2)

    def test_default_enabled_modem_target_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = audit(make_package(Path(tmp), modem_link=True))
        self.assertFalse(result.static_contract_present)
        self.assertTrue(any("default wants/requires" in x for x in result.blockers))

    def test_even_complete_static_contract_is_not_operational_readiness(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = audit(make_package(Path(tmp)))
        self.assertTrue(result.static_contract_present)
        # The command intentionally has no operational-ready state.
        self.assertIn("remains unproven", (Path(__file__).parents[1] /
                      "validate_policy_source.py").read_text())


if __name__ == "__main__":
    unittest.main()
