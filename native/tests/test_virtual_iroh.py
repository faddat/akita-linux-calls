# SPDX-License-Identifier: GPL-2.0-only
"""Check the launcher and private provisioning protocol without a real endpoint."""
import contextlib
import io
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import lab
import virtual_iroh as iro


class IrohLabTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.binary = Path(tmp.name) / "iroh"
        self.binary.write_bytes(b"\x7fELF\x02\x01" + bytes(12) + b"\xb7\x00" + bytes(4096))
        self.binary.chmod(0o700)

    def test_rejects_linked_executables_wrong_arch_and_loose_mode(self):
        linked = self.binary.with_name("alias")
        linked.symlink_to(self.binary)
        with self.assertRaises(ValueError):
            iro.kit(linked)
        for mode in (0o722, 0o600):
            self.binary.chmod(mode)
            with self.assertRaises(ValueError):
                iro.kit(self.binary)
        self.binary.chmod(0o700)
        self.binary.write_bytes(bytes(4096))
        with self.assertRaises(ValueError):
            iro.kit(self.binary)

    def test_unique_keys_generated_inside_the_guests(self):
        files = iro.kit(self.binary)
        identities = {"one": b"a" * 64 + b"\n", "two": b"b" * 64 + b"\n"}
        sent = {}
        def ssh(guest, args, *, input, timeout):
            command = args[0]
            self.assertIn(iro.GUARD, command)
            self.assertIn("linux,dummy-virt", command)
            self.assertIn("ip route show default", command)
            self.assertEqual(timeout, 30)
            reply = b""
            if "keygen --key" in command:
                self.assertIn("runuser -u handset", command)
                self.assertIn("1000:600:32", command)
                reply = identities[guest]
            elif "echo AKITA_IROH_READY" in command:
                sent[guest] = input
                reply = b"AKITA_IROH_READY\n"
            elif input:
                self.assertIn("sha256sum -c -", command)
                self.assertIn(input, files.values())
            return subprocess.CompletedProcess(args, 0, reply)
        with contextlib.redirect_stdout(io.StringIO()):
            iro.provision(files, ssh)
        self.assertEqual(sent, {"one": identities["two"], "two": identities["one"]})

    def test_refuses_reused_or_malformed_ids_before_pairing(self):
        files = iro.kit(self.binary)
        for reply in (b"z" * 64 + b"\n", b"0" * 64 + b"\n", b"bad\n", b"a" * 64 + b"\nsecret"):
            with self.subTest(reply=reply), patch.object(iro, "_send", return_value=reply) as send:
                with self.assertRaises(RuntimeError):
                    iro.provision(files, None)
                self.assertFalse(any(c.args[2] == iro.INSTALL for c in send.call_args_list))
        with self.assertRaises(ValueError):
            iro.provision(dict(files, unexpected=b"x"), None)

    def test_iroh_excludes_all_sip_profiles(self):
        with patch.object(lab, "ssh") as ssh:
            for extra in ({"low_data": True}, {"registered": True}, {"tls": True}):
                with self.assertRaises(ValueError):
                    lab.mobile("one", iro=True, **extra)
            ssh.assert_not_called()
            ssh.return_value.returncode = 0
            with contextlib.redirect_stdout(io.StringIO()):
                lab.mobile("two", iro=True)
            ssh.assert_called_once_with("two", ["/opt/akita-iroh/lab-ui 2 --iroh"], timeout=70)
