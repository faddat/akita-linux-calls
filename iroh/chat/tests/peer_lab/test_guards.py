# SPDX-License-Identifier: GPL-2.0-only
"""Pure fixture checks. No process, socket, namespace, toolchain or device."""

from email.message import Message
import importlib.util
import io
from pathlib import Path
import tempfile
import tomllib
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, Mock, call, patch


def module(name):
    spec = importlib.util.spec_from_file_location(
        name, Path(__file__).with_name(name + ".py")
    )
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


stage = module("prepare")
lab = module("run")


class Preparation(unittest.TestCase):
    def test_locked_copy_only_changes_selected_files(self):
        with tempfile.TemporaryDirectory() as scratch:
            output = Path(scratch).resolve() / "lab"
            stage.prepare(output)
            with self.assertRaises(ValueError):
                stage.prepare(output)
            self.assertEqual(
                (output / "Cargo.lock").read_bytes(),
                (stage.CORE / "Cargo.lock").read_bytes(),
            )
            manifest = tomllib.loads((output / "Cargo.toml").read_text())
            source = tomllib.loads((stage.CORE / "Cargo.toml").read_text())
            self.assertEqual(manifest["bin"][0]["name"], "mm-chat-peer-lab")
            self.assertEqual(manifest["lib"]["crate-type"], ["rlib"])
            self.assertEqual(manifest["dependencies"], source["dependencies"])
            changed = set()
            for file in (stage.CORE / "src").rglob("*.rs"):
                staged = (output / file.relative_to(stage.CORE)).read_text()
                if staged != file.read_text():
                    changed.add(file.name)
                if file.name in ("engine.rs", "peer.rs"):
                    self.assertEqual(staged.count(stage.BUILDER), 1)
                    self.assertEqual(staged.count("test-root.der"), 1)
                if file.name == "config.rs":
                    self.assertIn("let url = " + stage.LOCAL, staged)
            self.assertEqual(changed, {"engine.rs", "peer.rs", "config.rs", "main.rs"})
            self.assertIn(stage.GUARD, (output / "src/main.rs").read_text())
            self.assertEqual(stage.RELAY, lab.RELAY)

    def test_reject_source_drift_and_unexpected_relay_defaults(self):
        anchor = ".relay_mode(RelayMode::Default)"
        for name, text in (
            ("engine.rs", "changed"),
            ("peer.rs", anchor * 2),
            ("peer.rs", anchor + " RelayMode::Default"),
            ("another.rs", anchor),
            ("main.rs", "changed"),
            ("config.rs", "#[cfg(test)]let url = RelayMode::Default"),
        ):
            with self.subTest(name=name), self.assertRaises(ValueError):
                stage.adapt(name, text)

    def test_only_loopback_listeners_and_verified_tls(self):
        config = tomllib.loads(lab.CONFIG)
        self.assertFalse(config["enable_quic_addr_discovery"])
        self.assertEqual(config["relay_urls"], ["https://127.0.0.1:33443/"])
        self.assertEqual(config["tls"]["cert_mode"], "Manual")
        self.assertEqual(config["tls"]["https_bind_addr"], "127.0.0.1:33443")
        self.assertEqual(config["http_bind_addr"], "127.0.0.1:33080")
        self.assertEqual(config["metrics_bind_addr"], "127.0.0.1:33909")
        self.assertEqual(
            config["access"]["http"]["url"], "http://127.0.0.1:33910/admit"
        )
        self.assertIn("CaTlsConfig::custom_roots", stage.BUILDER)


class Namespace(unittest.TestCase):
    def setUp(self):
        self.system = Mock(environ={"MM_LAB_PARENT": "net:[2]"})
        self.system.getuid.return_value = self.system.geteuid.return_value = 0
        self.system.readlink.return_value = "net:[3]"
        self.mapping = Mock()
        self.mapping.return_value.read_text.return_value = "0 1000 1\n"
        self.link = Mock()
        self.link.if_nameindex.return_value = [(1, "lo")]
        self.udp = lab.udp
        self.ip, self.probe = Mock(), Mock()
        self.enterContext(
            patch.multiple(
                lab,
                os=self.system,
                Path=self.mapping,
                socket=self.link,
                sys=SimpleNamespace(
                    platform="linux", executable="/python", argv=["run.py"]
                ),
                ip=self.ip,
                udp=self.probe,
            )
        )

    def test_outer_user_only_requests_a_new_namespace(self):
        self.system.environ = {"OTHER": "ignored"}
        self.system.getuid.return_value = self.system.geteuid.return_value = 1000
        self.system.execvpe.side_effect = OSError
        with self.assertRaises(OSError):
            lab.prohibit_udp()
        _, argv, env = self.system.execvpe.call_args.args
        self.assertEqual(
            argv[:5], ["unshare", "--user", "--map-root-user", "--net", "--"]
        )
        self.assertEqual(env, {**lab.ENV, "MM_LAB_PARENT": "net:[3]"})
        self.link.if_nameindex.assert_not_called()
        self.ip.assert_not_called()

    def test_no_rules_on_host_or_with_other_interfaces(self):
        for parent, mapping, devices in (
            ("", "0 1000 1", [(1, "lo")]),
            ("net:[3]", "0 1000 1", [(1, "lo")]),
            ("net:[2]", "0 0 4294967295", [(1, "lo")]),
            ("net:[2]", "0 0 1", [(1, "lo")]),
            ("net:[2]", "0 1000 1", [(1, "lo"), (2, "other")]),
        ):
            self.system.environ["MM_LAB_PARENT"] = parent
            self.mapping.return_value.read_text.return_value = mapping
            self.link.if_nameindex.return_value = devices
            with self.assertRaises(ValueError):
                lab.prohibit_udp()
        self.ip.assert_not_called()
        self.probe.assert_not_called()

    def test_prohibit_both_families_then_probe(self):
        lab.prohibit_udp()
        for family in ("-4", "-6"):
            self.ip.assert_any_call(
                family, "rule", "add", "priority", "1", "ipproto", "udp", "prohibit"
            )
        self.probe.assert_called_once_with(True)

    def test_udp_probe_needs_actual_denial(self):
        self.link.socket.return_value = MagicMock()
        sock = self.link.socket.return_value.__enter__.return_value
        sock.recv.return_value = b"x"
        self.udp(False)
        sock.bind.assert_has_calls([call(("127.0.0.1", 0)), call(("::1", 0))])
        with self.assertRaises(ValueError):
            self.udp(True)
        sock.sendto.side_effect = PermissionError
        self.udp(True)
        with self.assertRaises(ValueError):
            self.udp(False)


class Registration(unittest.TestCase):
    def setUp(self):
        self.gate = lab.Admissions()
        self.a, self.b = SimpleNamespace(id="aa" * 32), SimpleNamespace(id="bb" * 32)
        self.gate.begin("bootstrap")
        self.assertTrue(self.gate.admit(self.a.id))
        self.assertTrue(self.gate.admit(self.b.id))
        self.gate.confirm(self.a, self.b, finish=True)

    def test_unsolicited_or_preconsent_client_latches_failure(self):
        self.assertFalse(self.gate.admit("cc" * 32))
        with self.assertRaises(ValueError):
            self.gate.begin("upgrade")

    def test_each_session_requires_two_originally_unseen_ids(self):
        self.gate.begin("upgrade")
        self.assertTrue(self.gate.admit(self.a.id))
        for _ in range(2):
            self.assertTrue(self.gate.admit("cc" * 32))
        with self.assertRaises(ValueError):
            self.gate.confirm(self.a, self.b)
        self.assertTrue(self.gate.admit("dd" * 32))
        self.gate.confirm(self.a, self.b, finish=True)
        self.gate.begin("upgrade")
        self.assertFalse(self.gate.admit("dd" * 32))
        with self.assertRaises(ValueError):
            self.gate.confirm(self.a, self.b)

    def test_deny_only_new_keys_and_keep_exact_original_pair(self):
        self.gate.begin("deny")
        for endpoint in (self.a.id, self.b.id):
            self.assertTrue(self.gate.admit(endpoint))
        for endpoint in ("cc" * 32, "dd" * 32):
            self.assertFalse(self.gate.admit(endpoint))
        self.gate.confirm(self.a, self.b, finish=True)

    def test_relay_proof_requires_both_byte_counters(self):
        def accept(a, b, audio, routes):
            self.assertEqual(routes, ("relay",))
            for endpoint in ("cc" * 32, "dd" * 32):
                self.assertFalse(self.gate.admit(endpoint))

        before = {"bytes_sent": 20, "bytes_recv": 30}
        after = {"bytes_sent": 8212, "bytes_recv": 8221}
        clients = Mock(return_value=before)
        with patch.multiple(
            lab,
            peer=Mock(accept=accept),
            voice=Mock(),
            clients=clients,
            metrics=Mock(return_value=after),
        ):
            with self.assertRaises(ValueError):
                lab.session(self.gate, self.a, self.b, route="relay", deny=True)
        clients.assert_called_once_with(2)

    def test_metrics_parser_requires_disconnect_accounting(self):
        body = (
            b"# test\nrelayserver_accepts_total 6\n"
            b"relayserver_bytes_sent_total 3021\nrelayserver_bytes_recv_total 3012\n"
        )
        with patch.object(lab.http.client, "HTTPConnection") as connect:
            response = connect.return_value.getresponse.return_value
            response.status = 200
            response.read.return_value = body
            with self.assertRaises(ValueError):
                lab.metrics()
            response.read.return_value += b"relayserver_disconnects_total 2\n"
            self.assertEqual(lab.clients(4)["bytes_recv"], 3012)
            connect.assert_called_with("127.0.0.1", 33909, timeout=2)

    def test_admission_callback_rejects_duplicate_headers(self):
        request = Mock(path="/admit", headers=Message(), wfile=io.BytesIO())
        request.server.gate = self.gate
        request.headers["X-Iroh-Endpoint-Id"] = self.a.id
        lab.Handler.do_POST(request)
        self.assertEqual(request.wfile.getvalue(), b"true")
        request.wfile = io.BytesIO()
        request.headers["X-Iroh-Endpoint-Id"] = self.b.id
        lab.Handler.do_POST(request)
        self.assertEqual(request.wfile.getvalue(), b"false")
        with self.assertRaises(ValueError):
            self.gate.confirm(self.a, self.b)


if __name__ == "__main__":
    unittest.main()
