import pathlib
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from backend import Baresip, classify_line, make_config, peer_summary
from safety import DialTargetError, configured_target, make_target, validate_private_bind, validate_secret


class DirectTLSProfile(unittest.TestCase):
    @staticmethod
    def options():
        return dict(bind_host="10.77.0.1", server_host="10.77.0.2", server_port=5061,
                    account_user="1001", lab_mode=True, lab_tls=True, low_data=True)

    def test_tls_only_profile(self):
        with tempfile.TemporaryDirectory() as tmp:
            profile = pathlib.Path(tmp) / "profile"
            make_config(profile, **self.options())
            config = (profile / "config").read_text()
            account = (profile / "accounts").read_text()
            for option in ("sip_transports          tls", "sip_trans_def           tls",
                           "sip_verify_server       yes", "dtls_srtp.so",
                           "/run/akita-tls/self.pem", "/run/akita-tls/peer.crt"):
                self.assertIn(option, config)
            self.assertIn(";transport=tls>", account)
            self.assertIn(";mediaenc=dtls_srtp", account)
            self.assertNotIn("auth_pass", account)

    def test_unsupported_destinations_and_credentials(self):
        with tempfile.TemporaryDirectory() as tmp:
            profile = pathlib.Path(tmp) / "profile"
            for patch in (dict(lab_mode=False), dict(server_host="10.77.0.3"), dict(account_user="111"),
                          dict(auth_user="1001"), dict(server_port=5060), dict(bind_host="127.0.0.1")):
                with self.subTest(patch=patch), self.assertRaises(ValueError):
                    make_config(profile, **(self.options() | patch))
                self.assertFalse(profile.exists())


class TargetTests(unittest.TestCase):
    def test_input_cannot_switch_peers(self):
        for value in ("sip:1001@10.2.3.4:5060", "1001@127.0.0.1:5060", "sip:1001@[", "sip:10\t01@localhost"):
            with self.subTest(value=value), self.assertRaises(DialTargetError):
                configured_target(value)
        self.assertEqual(configured_target("1001@localhost:5062"), "sip:1001@127.0.0.1:5062")
        self.assertEqual(configured_target("1001", "10.77.0.1", 5060), "sip:1001@10.77.0.1:5060")

    def test_invalid_account_characters(self):
        for value in ("a b", "a;other", "a\nb", "a\\b", "a\x00b", "a\tb", "x" * 129):
            with self.subTest(value=value), self.assertRaises(DialTargetError):
                validate_secret(value)

    def test_extension_maps_to_loopback_without_dialing(self):
        self.assertEqual(make_target("1002"), "sip:1002@127.0.0.1:5062")

    def test_private_and_local_targets_are_allowed(self):
        self.assertEqual(make_target("2001@192.168.1.40:5070"), "sip:2001@192.168.1.40:5070")
        self.assertEqual(make_target("sip:desk@phone.local"), "sip:desk@phone.local:5062")

    def test_public_and_credential_bearing_targets_are_rejected(self):
        for target in ("1002@example.com", "sip:1002@8.8.8.8", "sip:user:secret@192.168.1.2"):
            with self.subTest(target=target), self.assertRaises(DialTargetError):
                make_target(target)

    def test_public_bind_and_emergency_codes_are_rejected(self):
        for value in ("0.0.0.0", "8.8.8.8", "911", "112", "117"):
            with self.subTest(value=value), self.assertRaises(DialTargetError):
                validate_private_bind(value) if "." in value else make_target(value)

    def test_malformed_values_are_rejected(self):
        for target in ("", "911", "112", "1002@host.example", "sip:desk@192.168.1.8;transport=tcp", "sip:desk@127.0.0.1:0"):
            with self.subTest(target=target), self.assertRaises(DialTargetError):
                make_target(target)


class BackendTests(unittest.TestCase):
    def test_low_data_only_offers_opus_with_mono_cbr(self):
        with tempfile.TemporaryDirectory() as tmp:
            profile = pathlib.Path(tmp) / "profile"
            make_config(profile, bind_host="10.77.0.1", server_host="10.77.0.2",
                        server_port=5060, account_user="1001", lab_mode=True, low_data=True)
            config = (profile / "config").read_text()
            account = (profile / "accounts").read_text()
            self.assertIn("opus.so", config)
            self.assertNotIn("g711.so", config)
            self.assertIn("audio_codecs=opus/48000/2", account)
            self.assertNotIn("PCMU", account)
            self.assertIn("opus_bitrate            16000", config)
            self.assertIn("opus_cbr                yes", config)
            self.assertIn("opus_stereo             no", config)
            self.assertIn("opus_sprop_stereo       no", config)
            self.assertIn("audio_channels          1\n", config)

    def test_decline_and_remote_busy(self):
        self.assertEqual(classify_line("\r\rsip:1002@10.77.0.2:5060: session closed: 486 Busy Here"), "idle")
        self.assertEqual(classify_line("call: rejecting incoming call from sip:1001@10.77.0.1 (486 Busy Here)"), "idle")
        self.assertEqual(classify_line("sip:desk@10.77.0.2: session closed: Connection timed out"), "idle")

    def test_config_is_loopback_only_and_has_no_control_listener(self):
        with tempfile.TemporaryDirectory() as tmp:
            make_config(pathlib.Path(tmp) / "profile")
            config = (pathlib.Path(tmp) / "profile" / "config").read_text()
            accounts = (pathlib.Path(tmp) / "profile" / "accounts").read_text()
            self.assertIn("sip_listen              127.0.0.1:5060", config)
            self.assertNotIn("http.so", config)
            self.assertNotIn("ctrl_tcp", config)
            self.assertNotIn("auth_pass", accounts)

    def test_opt_in_account_config_binds_only_the_entered_private_address(self):
        with tempfile.TemporaryDirectory() as tmp:
            profile = pathlib.Path(tmp) / "profile"
            make_config(profile, bind_host="10.77.0.1", server_host="10.77.0.2",
                        server_port=5060, account_user="akita", auth_user="labuser",
                        auth_pass="test-only-secret")
            self.assertIn("sip_listen              10.77.0.1:5060", (profile / "config").read_text())
            self.assertIn("auth_user=labuser", (profile / "accounts").read_text())
            self.assertEqual((profile / "accounts").stat().st_mode & 0o777, 0o600)

    def test_lab_profile_uses_fixed_private_bind_and_g711_pcmu(self):
        with tempfile.TemporaryDirectory() as tmp:
            profile = pathlib.Path(tmp) / "profile"
            make_config(profile, bind_host="10.77.0.1", server_host="10.77.0.2",
                        server_port=5060, account_user="1001", lab_mode=True)
            config = (profile / "config").read_text()
            account = (profile / "accounts").read_text()
            self.assertIn("sip_listen              10.77.0.1:5060", config)
            self.assertIn("audio_srate             8000", config)
            self.assertIn("audio_codecs=PCMU/8000/1", account)
            self.assertIn("<sip:1001@10.77.0.1>", account)
            self.assertNotIn("auth_pass", account)

    def test_call_state_lines(self):
        incoming = "sip:1002@10.77.0.2: Incoming call from: sip:1001@10.77.0.1"
        self.assertEqual(classify_line(incoming), "incoming")
        self.assertEqual(classify_line("Call answered: sip:1002@10.77.0.2"), "active")
        self.assertEqual(classify_line("alice@10.77.0.1: Call established: sip:bob@10.77.0.2:5062"), "active")
        self.assertEqual(classify_line("Call with sip:peer@10.77.0.2 terminated (duration: 4 secs)"), "idle")
        self.assertEqual(classify_line("sip:alice@10.77.0.1:5060: Call with sip:bob@10.77.0.2:5062 terminated (duration: 13 secs)"), "idle")
        self.assertEqual(classify_line("Call with sip:peer@10.77.0.2 ringing"), "ringing")
        self.assertEqual(classify_line("call: SIP Progress: 180 Ringing (/)"), "ringing")
        self.assertEqual(classify_line("\x1b[32mCall established: sip:bob@10.77.0.2\x1b[0m"), "active")
        self.assertIsNone(classify_line("menu '/acceptdir ... Accept incoming call with audio and video'"))
        self.assertEqual(peer_summary(incoming), "Peer 1001")

    def test_backend_uses_a_tty_for_stdio_commands(self):
        with tempfile.TemporaryDirectory() as tmp:
            executable = pathlib.Path(tmp) / "baresip"
            executable.write_text(
                "#!/bin/sh\necho ARGS:$*\nwhile IFS= read -r line; do echo GOT:$line; [ \"$line\" = q ] && exit 0; done\n",
                encoding="utf-8",
            )
            executable.chmod(0o700)
            received = []
            events = {item: threading.Event() for item in ("ARGS:-f", "/dial sip:1002@10.77.0.2:5060", "/accept", "/hangup")}

            def on_line(line):
                received.append(line)
                for item, event in events.items():
                    if item in line:
                        event.set()

            backend = Baresip(on_line, executable=str(executable))
            try:
                backend.start(bind_host="10.77.0.1", server_host="10.77.0.2", lab_mode=True)
                self.assertTrue(events["ARGS:-f"].wait(2), received)
                backend.dial("sip:1002@10.77.0.2:5060")
                self.assertTrue(events["/dial sip:1002@10.77.0.2:5060"].wait(2), received)
                self.assertTrue(any("-n 10.77.0.1" in line for line in received), received)
                backend.answer()
                self.assertTrue(events["/accept"].wait(2), received)
                backend.hangup()
                self.assertTrue(events["/hangup"].wait(2), received)
                self.assertTrue(backend.running)
            finally:
                backend.close()


if __name__ == "__main__":
    unittest.main()
