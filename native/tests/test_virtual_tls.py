# SPDX-License-Identifier: GPL-2.0-only
"""Offline tests for virtual TLS guest provisioning and certificate pinning."""
import contextlib
import io
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import virtual_pbx
import virtual_tls


CERT_ONE = b"-----BEGIN CERTIFICATE-----\npublic-one\n-----END CERTIFICATE-----\n"
CERT_TWO = b"-----BEGIN CERTIFICATE-----\npublic-two\n-----END CERTIFICATE-----\n"


class ScriptTests(unittest.TestCase):
    def test_reuses_exact_private_virtual_guard(self):
        self.assertTrue(virtual_tls.GENERATE.startswith(virtual_pbx.GUARD))
        self.assertTrue(virtual_tls.INSTALL_PEER.startswith(virtual_pbx.GUARD))
        for command in (virtual_tls.GENERATE, virtual_tls.INSTALL_PEER):
            self.assertIn("akita.lab=virt", command)
            self.assertIn("akita.peer=$id", command)
            self.assertIn("test -z \"$(ip route show default)\"", command)
            self.assertIn("test -z \"$(ip -6 route show default)\"", command)
            self.assertIn("10.77.0.$id/24", command)

    def test_generation_is_guest_local_short_lived_and_private(self):
        command = virtual_tls.GENERATE
        for expected in (
            "test ! -e \"$d\" && test ! -L \"$d\"",
            "openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256",
            "-sha256 -days 1 -nodes",
            'subjectAltName=IP:10.77.0.$id',
            "basicConstraints=critical,CA:FALSE",
            "keyUsage=critical,digitalSignature",
            "extendedKeyUsage=serverAuth",
            '"$d/self.crt" "$d/.self.key" >"$d/self.pem"',
            'chown handset:handset "$d/self.crt" "$d/self.pem"',
            'chmod 600 "$d/self.crt" "$d/self.pem"',
            'cat "$d/self.crt"',
        ):
            self.assertIn(expected, command)
        self.assertNotIn("ssh-keygen", command)

    def test_peer_install_is_exact_leaf_and_verifies_ip_and_server_purpose(self):
        command = virtual_tls.INSTALL_PEER
        self.assertIn("cat >\"$d/.peer.crt\"", command)
        self.assertIn('openssl verify -purpose sslserver -verify_ip "10.77.0.$peer"', command)
        self.assertIn('-CAfile "$d/.peer.crt" "$d/.peer.crt"', command)
        self.assertIn('chmod 600 "$d/.peer.crt"', command)
        self.assertIn('chown handset:handset "$d/.peer.crt"', command)
        self.assertIn('mv "$d/.peer.crt" "$d/peer.crt"', command)
        self.assertIn('test ! -e "$d/peer.crt" && test ! -L "$d/peer.crt"', command)
        self.assertNotIn("/etc/ssl", command)
        self.assertNotIn("update-ca-certificates", command)


class ProvisionTests(unittest.TestCase):
    def test_provision_uses_pinned_ssh_for_public_exchange_only(self):
        ssh = Mock(side_effect=[
            SimpleNamespace(returncode=0, stdout=CERT_ONE),
            SimpleNamespace(returncode=0, stdout=CERT_TWO),
            SimpleNamespace(returncode=0, stdout=b"AKITA_TLS_PEER_READY\n"),
            SimpleNamespace(returncode=0, stdout=b"AKITA_TLS_PEER_READY\n"),
        ])
        output = io.StringIO()
        with patch.object(virtual_tls, "verify_certificate") as verify:
            with contextlib.redirect_stdout(output):
                virtual_tls.provision(ssh)

        self.assertEqual(verify.call_args_list, [call(CERT_ONE, "10.77.0.1"), call(CERT_TWO, "10.77.0.2")])
        calls = ssh.call_args_list
        self.assertEqual([item.args[0] for item in calls], ["one", "two", "one", "two"])
        self.assertEqual([item.kwargs["timeout"] for item in calls], [30, 30, 30, 30])
        self.assertEqual(calls[0].kwargs["input"], b"")
        self.assertEqual(calls[1].kwargs["input"], b"")
        self.assertEqual(calls[2].kwargs["input"], CERT_TWO)
        self.assertEqual(calls[3].kwargs["input"], CERT_ONE)
        self.assertIn("Guest-owned TLS certificates", output.getvalue())
        for item in calls:
            self.assertNotIn(b"PRIVATE KEY", item.kwargs["input"])
            self.assertNotIn("PRIVATE KEY", repr(item.args[1]))

    def test_generation_failure_stops_before_exchange(self):
        ssh = Mock(return_value=SimpleNamespace(returncode=1, stdout=b""))
        with self.assertRaisesRegex(RuntimeError, "guarded guest"):
            virtual_tls.provision(ssh)
        self.assertEqual(ssh.call_count, 1)

    def test_invalid_public_certificate_stops_before_exchange(self):
        ssh = Mock(return_value=SimpleNamespace(returncode=0, stdout=b"not a certificate"))
        with self.assertRaisesRegex(ValueError, "one PEM certificate"):
            virtual_tls.provision(ssh)
        self.assertEqual(ssh.call_count, 1)

    def test_private_key_in_guest_response_is_rejected(self):
        ssh = Mock(return_value=SimpleNamespace(
            returncode=0,
            stdout=CERT_ONE + b"-----BEGIN PRIVATE KEY-----\nnever-send\n",
        ))
        with self.assertRaisesRegex(ValueError, "unexpected certificate data"):
            virtual_tls.provision(ssh)
        self.assertEqual(ssh.call_count, 1)

    def test_duplicate_guest_certificates_are_rejected(self):
        ssh = Mock(side_effect=[
            SimpleNamespace(returncode=0, stdout=CERT_ONE),
            SimpleNamespace(returncode=0, stdout=CERT_ONE),
        ])
        with patch.object(virtual_tls, "verify_certificate"):
            with self.assertRaisesRegex(RuntimeError, "duplicate"):
                virtual_tls.provision(ssh)
        self.assertEqual(ssh.call_count, 2)

    def test_peer_install_failure_is_generic(self):
        ssh = Mock(side_effect=[
            SimpleNamespace(returncode=0, stdout=CERT_ONE),
            SimpleNamespace(returncode=0, stdout=CERT_TWO),
            SimpleNamespace(returncode=1, stdout=b"private peer error"),
        ])
        with patch.object(virtual_tls, "verify_certificate"):
            with self.assertRaisesRegex(RuntimeError, "peer certificate installation failed") as error:
                virtual_tls.provision(ssh)
        self.assertNotIn("private peer error", str(error.exception))
        self.assertEqual(ssh.call_count, 3)

    def test_brief_rtc_difference_rechecks_the_same_leaf(self):
        early = SimpleNamespace(returncode=1, stderr=b"certificate is not yet valid")
        good = SimpleNamespace(returncode=0, stderr=b"")
        with patch.object(virtual_tls.subprocess, "run", side_effect=[early, good]) as verify, \
                patch.object(virtual_tls.time, "sleep") as wait:
            virtual_tls.verify_certificate(CERT_ONE, "10.77.0.1", openssl="openssl")
        self.assertEqual(verify.call_count, 2)
        self.assertEqual(verify.call_args_list[0], verify.call_args_list[1])
        wait.assert_called_once()

    def test_certificate_error_does_not_print_openssl_details(self):
        fake_openssl = Mock(return_value=SimpleNamespace(returncode=1, stdout=b"", stderr=b"private detail"))
        with patch.object(virtual_tls.subprocess, "run", fake_openssl):
            with self.assertRaisesRegex(ValueError, "IP and server-purpose") as error:
                virtual_tls.verify_certificate(CERT_ONE, "10.77.0.1", openssl="openssl")
        self.assertNotIn("private detail", str(error.exception))
        args = fake_openssl.call_args.args[0]
        self.assertIn("-purpose", args)
        self.assertIn("sslserver", args)
        self.assertIn("-verify_ip", args)
        self.assertIn("10.77.0.1", args)


@unittest.skipUnless(shutil.which("openssl"), "OpenSSL unavailable for optional offline check")
class OpenSSLTests(unittest.TestCase):
    def test_ephemeral_leaf_verifies_only_for_its_san_and_server_purpose(self):
        openssl = shutil.which("openssl")
        with tempfile.TemporaryDirectory(prefix="akita-tls-test-") as directory:
            cert = Path(directory) / "leaf.crt"
            key = Path(directory) / "leaf.key"
            made = subprocess.run([
                openssl, "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256",
                "-sha256", "-days", "1", "-nodes", "-subj", "/CN=10.77.0.1",
                "-addext", "subjectAltName=IP:10.77.0.1",
                "-addext", "basicConstraints=critical,CA:FALSE",
                "-addext", "keyUsage=critical,digitalSignature",
                "-addext", "extendedKeyUsage=serverAuth",
                "-keyout", str(key), "-out", str(cert),
            ], stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
            self.assertEqual(made.returncode, 0, made.stderr.decode(errors="replace"))
            certificate = cert.read_bytes()
        virtual_tls.verify_certificate(certificate, "10.77.0.1", openssl=openssl)
        with self.assertRaisesRegex(ValueError, "10.77.0.2"):
            virtual_tls.verify_certificate(certificate, "10.77.0.2", openssl=openssl)


if __name__ == "__main__":
    unittest.main()
