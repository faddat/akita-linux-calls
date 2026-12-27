import contextlib
import io
import json
import os
import sys
import tempfile
import time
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
                "modem.generic.access-technologies.length: 2\n"
                "modem.generic.access-technologies.value[1]: lte\n"
                "modem.generic.access-technologies.value[2]: lte, unknown-carrier\n"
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

    def test_mmcli_indexed_access_technology_array_is_allowlisted(self):
        def fake_which(name):
            return "/fixture/mmcli" if name == "mmcli" else None

        def fake_run(argv, timeout=4.0):
            if argv == ["/fixture/mmcli", "--list-modems"]:
                return 0, "/org/freedesktop/ModemManager1/Modem/2 [fixture] modem\n"
            return 0, (
                "modem.generic.state: connected\n"
                "modem.generic.access-technologies.length: 2\n"
                "modem.generic.access-technologies.value[1]: lte\n"
                "modem.generic.access-technologies.value[2]: nr5g, private-network-name\n"
                "modem.generic.signal-quality.value: 55\n"
                "modem.generic.operator-name: Do not print this\n"
            )

        with patch.object(readiness.shutil, "which", side_effect=fake_which), patch.object(
            readiness, "run_tool", side_effect=fake_run
        ):
            output = "\n".join(readiness.modemmanager_summary())
        self.assertIn("state=connected, access=lte,nr5g, signal=55", output)
        self.assertNotIn("private-network-name", output)
        self.assertNotIn("Do not print this", output)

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
            with patch.object(readiness, "sitd_voice_summary") as voice:
                result = readiness.main()
            voice.assert_not_called()
        self.assertEqual(result, 0)
        self.assertIn("IPv4 default route: present on rmnet0", out.getvalue())
        self.assertIn("state=registered, access=lte", out.getvalue())
        self.assertIn("Probe is read-only", out.getvalue())


class SitdVoiceTests(unittest.TestCase):
    unavailable = "SITD IMS voice indicator: unavailable"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.run = Path(tmp.name).resolve() / "omamobile-sit"
        self.run.mkdir(mode=0o700)
        self.path = self.run / "state.json"
        self.now = int(time.time())
        self.modem = dict(present=True, stage="running", state="registered", registration="home",
                          radio="on", sim={"state": "ready"}, ims="registered", voice=True, ready=True,
                          data=True, sms=True, operator="Private Carrier", apn={"value": "private.example"})
        self.state = dict(updated=self.now, modem=self.modem, calls=[], sms={"unread": 0})
        self.write()

    def write(self, raw=None):
        self.path.write_bytes(json.dumps(self.state).encode() if raw is None else raw)
        self.path.chmod(0o644)
        os.utime(self.path, (self.now, self.now))

    def report(self, path=None):
        with patch.object(readiness.time, "time", return_value=self.now):
            return readiness.sitd_voice_summary(path or self.path, owner=os.geteuid())

    def test_yes_is_a_fixed_label_independent_of_data(self):
        self.assertEqual(self.report(), "SITD IMS voice indicator: yes")
        self.modem.update(registration="roaming", data=False)
        self.write()
        self.assertEqual(self.report(), "SITD IMS voice indicator: yes")

    def test_normal_cli_uses_fixed_path_even_with_runtime_override(self):
        out = io.StringIO()
        with (
            patch.object(sys, "argv", ["readiness.py"]),
            patch.dict(os.environ, {"OMAMOBILE_SIT_RUN": str(self.run)}),
            patch.object(readiness, "pci_summary", return_value=[]),
            patch.object(readiness, "rmnet_summary", return_value=([], set())),
            patch.object(readiness, "default_rmnet_routes", return_value=[]),
            patch.object(readiness.shutil, "which", return_value=None),
            patch.object(readiness, "_sitd_snapshot", side_effect=PermissionError) as snapshot,
            contextlib.redirect_stdout(out),
        ):
            self.assertEqual(readiness.main(), 0)
        snapshot.assert_called_once_with(Path("/run/omamobile-sit/state.json"), 0)
        self.assertIn(self.unavailable, out.getvalue())

    def test_connected_data_or_sms_only_ims_does_not_imply_voice(self):
        for ims in ("registered", "failed", "off"):
            self.modem.update(ims=ims, sms=ims == "registered", voice=False, ready=False)
            self.write()
            self.assertEqual(self.report(), "SITD IMS voice indicator: no")

    def test_inconsistent_or_incomplete_evidence(self):
        for key, value in (("present", 1), ("stage", "starting"), ("voice", "true"), ("ready", 1),
                           ("ready", False), ("ims", "off"), ("registration", "searching"),
                           ("state", "searching"), ("radio", "off"), ("sim", []), ("sim", {"state": "pin"})):
            with self.subTest(key=key), patch.dict(self.modem, {key: value}):
                self.write()
                self.assertEqual(self.report(), self.unavailable)
        del self.modem["voice"]
        self.write()
        self.assertEqual(self.report(), self.unavailable)

    def test_stale_or_future_timestamps_and_mtime(self):
        for age in (-1, readiness.SITD_MAX_AGE + 1):
            with patch.dict(self.state, {"updated": self.now - age}):
                self.write()
                self.assertEqual(self.report(), self.unavailable)
            self.write()
            os.utime(self.path, (self.now, self.now - age))
            self.assertEqual(self.report(), self.unavailable)

    def test_invalid_duplicate_or_oversized_documents(self):
        fresh = self.path.read_bytes()
        for raw in (b"[]", b"{", b"\xff", b"[" * 2000 + b"]" * 2000,
                    fresh.replace(b'"voice": true', b'"voice": false, "voice": true'),
                    fresh.replace(b'"unread": 0', b'"unread": NaN'),
                    fresh + b" " * readiness.SITD_LIMIT):
            self.write(raw)
            self.assertEqual(self.report(), self.unavailable)

    def test_wrong_shape_or_replaced_snapshot(self):
        self.state["calls"] = [{"direction": "incoming", "state": "ringing-in", "number": "private"}]
        self.write()
        self.assertEqual(self.report(), self.unavailable)
        self.state["calls"] = []
        self.write()
        replacement = self.run / "state.tmp"
        replacement.write_bytes(self.path.read_bytes())
        read = os.read

        def replace_during_read(fd, size):
            replacement.replace(self.path)
            return read(fd, size)

        with patch.object(readiness.os, "read", side_effect=replace_during_read):
            self.assertEqual(self.report(), self.unavailable)

    def test_refuses_unsafe_files_directories_and_links(self):
        self.assertEqual(readiness.sitd_voice_summary(self.path, owner=os.geteuid() + 1), self.unavailable)
        alias = self.run.parent / "alias"
        alias.symlink_to(self.run)
        self.assertEqual(self.report(alias / "state.json"), self.unavailable)
        self.run.chmod(0o777)
        self.assertEqual(self.report(), self.unavailable)
        self.run.chmod(0o700)
        self.path.chmod(0o600)
        self.assertEqual(self.report(), self.unavailable)
        self.path.chmod(0o644)
        target = self.run / "other.json"
        os.link(self.path, target)
        self.assertEqual(self.report(), self.unavailable)
        self.path.unlink()
        self.assertEqual(self.report(), self.unavailable)
        self.assertEqual(self.report(target), self.unavailable)
        self.path.symlink_to(target)
        self.assertEqual(self.report(), self.unavailable)
        self.path.unlink()
        os.mkfifo(self.path)
        self.assertEqual(self.report(), self.unavailable)


if __name__ == "__main__":
    unittest.main()
