import contextlib
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import readiness


class ReadinessTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.sysroot = self.root / "sys"
        self.procroot = self.root / "proc"
        self.net = self.sysroot / "class/net"
        self.net.mkdir(parents=True)
        (self.sysroot / "bus/pci/devices").mkdir(parents=True)
        (self.procroot / "net").mkdir(parents=True)

    def tearDown(self):
        self.temp.cleanup()

    def test_no_modem_or_interfaces_is_not_an_error(self):
        lines, names = readiness.rmnet_summary(self.sysroot)
        self.assertEqual(names, set())
        self.assertIn("no rmnet interfaces", lines[0])
        self.assertEqual(readiness.default_rmnet_routes(self.procroot, names), [
            "IPv4 route: /proc/net/route unavailable"
        ])

    def test_rmnet_presence_and_default_route(self):
        iface = self.net / "rmnet0"
        iface.mkdir()
        (iface / "operstate").write_text("up\n")
        (iface / "carrier").write_text("1\n")
        (self.procroot / "net/route").write_text(
            "Iface Destination Gateway Flags RefCnt Use Metric Mask\n"
            "rmnet0 00000000 0100000A 0003 0 0 100 00000000\n"
            "wlan0 00000000 00000000 0001 0 0 600 00000000\n"
        )
        lines, names = readiness.rmnet_summary(self.sysroot)
        self.assertEqual(names, {"rmnet0"})
        self.assertIn("operstate=up, carrier=1", lines[1])
        self.assertEqual(readiness.default_rmnet_routes(self.procroot, names), [
            "IPv4 default route: present on rmnet0"
        ])

    def test_modemmanager_summary_filters_identifiers(self):
        def fake_which(name):
            return "/fixture/mmcli" if name == "mmcli" else None

        def fake_run(argv, timeout=4.0):
            if argv == ["/fixture/mmcli", "--list-modems"]:
                return 0, "/org/freedesktop/ModemManager1/Modem/0 [test] modem\n"
            self.assertEqual(argv[1], "--modem=/org/freedesktop/ModemManager1/Modem/0")
            self.assertEqual(argv[2], "--output-keyvalue")
            return 0, (
                "modem.generic.state: registered\n"
                "modem.generic.access-technologies: lte\n"
                "modem.generic.signal-quality.value: 76\n"
                "modem.generic.equipment-identifier: 123456789012345\n"
                "modem.generic.operator-name: Example Carrier\n"
            )

        with patch.object(readiness.shutil, "which", side_effect=fake_which), patch.object(
            readiness, "run_tool", side_effect=fake_run
        ):
            output = "\n".join(readiness.modemmanager_summary())
        self.assertIn("state=registered", output)
        self.assertIn("access=lte", output)
        self.assertIn("signal=76", output)
        self.assertNotIn("123456789012345", output)
        self.assertNotIn("Example Carrier", output)

    def test_full_probe_with_fake_client_binaries(self):
        bindir = self.root / "bin"
        bindir.mkdir()
        nmcli = bindir / "nmcli"
        nmcli.write_text(
            "#!/bin/sh\nprintf 'rmnet0:gsm:connected\\nwlan0:wifi:connected\\n'\n"
        )
        mmcli = bindir / "mmcli"
        mmcli.write_text(
            "#!/bin/sh\n"
            "if [ \"$1\" = \"--list-modems\" ]; then "
            "printf '/org/freedesktop/ModemManager1/Modem/0 [fixture] modem\\n'; exit 0; fi\n"
            "printf 'modem.generic.state: registered\\nmodem.generic.access-technologies: lte\\n'\n"
        )
        nmcli.chmod(0o755)
        mmcli.chmod(0o755)
        iface = self.net / "rmnet0"
        iface.mkdir()
        (iface / "operstate").write_text("up\n")
        (iface / "carrier").write_text("1\n")
        (self.procroot / "net/route").write_text(
            "Iface Destination Gateway Flags RefCnt Use Metric Mask\n"
            "rmnet0 00000000 00000000 0001 0 0 100 00000000\n"
        )
        argv = ["readiness.py", "--sys-root", str(self.sysroot), "--proc-root", str(self.procroot)]
        out = io.StringIO()
        with patch.dict(os.environ, {"PATH": str(bindir)}), patch.object(sys, "argv", argv), contextlib.redirect_stdout(out):
            result = readiness.main()
        self.assertEqual(result, 0)
        self.assertIn("IPv4 default route: present on rmnet0", out.getvalue())
        self.assertIn("state=registered, access=lte", out.getvalue())
        self.assertIn("Probe is read-only", out.getvalue())


if __name__ == "__main__":
    unittest.main()
