# SPDX-License-Identifier: GPL-2.0-only
"""Offline Linux chat fixtures. No GTK, live interfaces or real identities."""

import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

LINUX = Path(__file__).resolve().parents[1] / "chat/linux"
sys.path.insert(0, str(LINUX))
import chat  # noqa: E402

SELF = "0a" * 32
FRIEND = "b1" * 32
IP = "10.77.0.2"
READY = dict(type="ready", id=SELF, addr=IP + ":32123", invite="mm1.opaque", extra=1)
RELAY_READY = dict(type="ready", profile="relay", id=SELF, relay="node.example.", invite="mmr1.opaque-A_2")


class LinuxTests(unittest.TestCase):
    def test_explicit_relay_start_uses_separate_private_directory_and_no_bind(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, XDG_STATE_HOME=tmp), \
                patch("chat.subprocess.Popen") as popen, patch("chat.threading.Thread"):
            with self.assertRaises(ValueError):
                chat.Endpoint("/test/helper")
            with self.assertRaises(ValueError):
                chat.Endpoint("/test/helper", IP, relay=True)
            popen.assert_not_called()
            direct = Path(chat.identity_dir())
            relay = chat.Endpoint("/test/helper", relay=True)
            directory = Path(tmp, "mm-chat-relay")
            self.assertNotEqual(directory, direct)
            self.assertEqual(stat.S_IMODE(directory.stat().st_mode), 0o700)
            self.assertEqual(chat.identity_dir(relay=True), str(directory))
            self.assertEqual(relay.outbox.get_nowait(), {"type": "start", "dir": str(directory), "profile": "relay"})
            self.assertTrue(relay.outbox.empty())
            relay.stop()
            directory.rmdir()
            directory.symlink_to(direct)
            with self.assertRaises(OSError):
                chat.Endpoint("/test/helper", relay=True)
            popen.assert_called_once()

    def test_only_eligible_networks_and_explicit_loopback(self):
        addresses = ("10.77.0.2", "172.16.3.2", "192.168.1.2", "169.254.1.20", "169.254.0.22",
                     "169.254.255.8", "172.32.1.2", "100.64.0.1", "192.0.2.1", "8.8.8.8", "127.0.0.1")
        info = [{"family": "inet", "local": addr} for addr in addresses]
        link = {"ifname": "eth1", "flags": ["UP"], "addr_info": info}
        data = [link, dict(link, ifname="other", flags=["UP", "NO-CARRIER"])]
        with patch("chat.subprocess.run") as run:
            self.assertEqual(chat.local_addresses(True), [("127.0.0.1", "Loopback test")])
            run.assert_not_called()
            run.return_value.stdout = json.dumps(data)
            self.assertEqual(chat.local_addresses(), [(ip, "eth1") for ip in addresses[:4]])
            self.assertEqual(run.call_args.args[0], ["ip", "-j", "address", "show", "up"])
            run.return_value.stdout = b"junk"
            self.assertEqual(chat.local_addresses(), [])
            run.side_effect = FileNotFoundError()
            self.assertEqual(chat.local_addresses(), [])

    def test_identity_directory_is_private_stable_and_not_a_symlink(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, XDG_STATE_HOME=tmp):
            path = Path(chat.identity_dir())
            self.assertEqual(path, Path(tmp, "mm-chat"))
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o700)
            self.assertEqual(chat.identity_dir(), str(path))
            self.assertEqual(list(path.iterdir()), [])
            path.chmod(0o750)
            with self.assertRaises(OSError):
                chat.identity_dir()
            path.rmdir()
            path.symlink_to(tmp)
            with self.assertRaises(OSError):
                chat.identity_dir()

    def test_lab_control_exclusion_is_exact_and_wireless_is_preferred(self):
        def link(name, address, mac=""):
            return {"ifname": name, "address": mac, "flags": ["UP"],
                    "addr_info": [{"family": "inet", "local": address}]}
        data = [link("eth0", "10.0.2.15", "52:54:00:ab:22:01"), link("eth1", IP),
                link("usb0", "169.254.42.1"), link("wlp1s0", "192.168.2.5")]
        data[1]["addr_info"].insert(0, {"family": "inet6", "local": "fe80::42"})
        with patch("chat.subprocess.run") as run:
            def ip_call(argv, **kwargs):
                # iproute2 omits link-layer addresses for the -4 family.
                rows = [{k: v for k, v in row.items() if k != "address"} for row in data] if "-4" in argv else data
                return subprocess.CompletedProcess(argv, 0, json.dumps(rows))

            run.side_effect = ip_call
            self.assertEqual(chat.local_addresses(), [("192.168.2.5", "wlp1s0"),
                                                       (IP, "eth1"), ("169.254.42.1", "usb0")])
            data[0]["address"] = "02:00:00:11:22:33"
            del data[1:]
            self.assertEqual(chat.local_addresses(), [("10.0.2.15", "eth0")])

    def test_qr_uses_stdin_without_a_file(self):
        with patch("chat.subprocess.run") as run:
            run.return_value.stdout = b"picture"
            self.assertEqual(chat.qr_png(" private-invite\n"), b"picture")
            self.assertEqual(run.call_args.kwargs["input"], b"private-invite")
            self.assertNotIn("private-invite", run.call_args.args[0])
            self.assertEqual(run.call_args.args[0][-2:], ["-o", "-"])

    def test_child_stdio_exact_start_and_bounded_shutdown(self):
        program = """
import sys,json
assert json.loads(input()) == {"type":"start","dir":"/test/dir","bind":"127.0.0.1","port":0}
print('{"type":"ready"}')
for line in sys.stdin:
    cmd = json.loads(line)
    if cmd["type"] == "stop":
        break
    print(json.dumps(cmd, ensure_ascii=False))
else:
    raise SystemExit(1)
"""
        popen = subprocess.Popen

        def fake(argv, **kwargs):
            self.assertEqual(argv, ["/test/helper", "--stdio"])
            self.assertIs(kwargs["stderr"], subprocess.DEVNULL)
            return popen([sys.executable, "-I", "-B", "-u", "-c", program], **kwargs)

        with patch("chat.identity_dir", return_value="/test/dir"), patch("chat.subprocess.Popen", side_effect=fake):
            endpoint = chat.Endpoint("/test/helper", "127.0.0.1")
        try:
            command = {"type": "send", "text": "🙂\n" + "\t" * 4089, "tag": 1}
            endpoint.send(command)
            self.assertEqual(endpoint.inbox.get(timeout=3), {"type": "ready"})
            self.assertEqual(endpoint.inbox.get(timeout=3), command)
        finally:
            start = time.monotonic()
            endpoint.stop()
            endpoint.stop()
        self.assertLess(time.monotonic() - start, 0.5)
        self.assertEqual(endpoint.process.wait(timeout=5), 0)
        with self.assertRaises(OSError):
            endpoint.send(command)


class ChatTests(unittest.TestCase):
    def setUp(self):
        self.send = Mock()
        self.c = chat.Chat(self.send, IP)
        self.c.event(READY)

    def outgoing(self):
        self.c.connect("  mm1.other \n")
        self.send.assert_called_with({"type": "connect", "invite": "mm1.other"})
        self.c.event(dict(type="connecting", peer=FRIEND))
        self.c.event(dict(type="connected", peer=FRIEND))

    def test_no_auto_connections_and_only_exact_consent(self):
        self.assertEqual(self.c.state, "ready")
        self.c.event(dict(type="incoming", peer=FRIEND))
        self.c.connect("other")
        self.c.respond(SELF, True)
        self.c.event(dict(type="message", peer=FRIEND, text="early", tag=4))
        self.assertFalse(self.c.messages)
        self.send.assert_not_called()
        self.c.respond(FRIEND, True)
        self.send.assert_called_once_with({"type": "accept", "peer": FRIEND})
        self.assertFalse(self.c.send("too soon"))
        self.c.event(dict(type="connected", peer=FRIEND, unknown="ignored"))
        self.assertEqual(self.c.state, "connected")
        self.assertEqual("".join(chat.grouped_id(FRIEND).split()), FRIEND)

    def test_relay_invites_never_cross_into_lan_and_keep_exact_consent(self):
        remote = chat.Chat(self.send, relay=True)
        remote.event(RELAY_READY)
        self.assertEqual(remote.addr, "")
        self.assertEqual(remote.relay, "node.example")
        with self.assertRaises(ValueError):
            self.c.connect(remote.invite)
        for bad in (self.c.invite, "mmr1.", "mmr1.invalid.payload", "mmr1.á", "mmr1." + "A" * 252):
            with self.assertRaises(ValueError):
                remote.connect(bad)
        remote.event(dict(type="incoming", peer=FRIEND))
        remote.respond(SELF, True)
        self.send.assert_not_called()
        remote.respond(FRIEND, True)
        self.send.assert_called_once_with(dict(type="accept", peer=FRIEND))
        remote.event(dict(type="connected", peer=FRIEND))
        remote.event(dict(type="disconnected", reason="ended"))
        self.assertEqual(remote.invite, RELAY_READY["invite"])
        self.assertEqual(remote.relay, "node.example")
        other = "mmr1." + "A" * 251
        remote.connect(" " + other + "\n")
        self.send.assert_called_with(dict(type="connect", invite=other))

    def test_ready_validates_expected_mode_and_relay_hostname(self):
        invalid = [dict(RELAY_READY, profile="lan"), dict(RELAY_READY, invite=READY["invite"]),
                   dict(RELAY_READY, addr=READY["addr"]), READY]
        invalid += [dict(RELAY_READY, relay=name) for name in
                    (None, "", ".", "foo..example", "-foo.example", "x" * 64 + ".example",
                     "https://bad.example", "bad\nname", "foo:1234", "<b>relay</b>")]
        for event in invalid:
            remote = chat.Chat(self.send, relay=True)
            with self.assertRaises(ValueError):
                remote.event(event)
            self.assertEqual(remote.state, "starting")
            self.assertFalse(remote.own_id or remote.invite or remote.relay)
        for event in (RELAY_READY, dict(READY, profile="relay"), dict(READY, relay="unexpected.example")):
            with self.assertRaises(ValueError):
                chat.Chat(self.send, IP).event(event)

    def test_relay_errors_clear_and_preserve_the_failure_notice(self):
        for code in ("relay_unavailable", "relay_lost"):
            remote = chat.Chat(self.send, relay=True)
            if code == "relay_lost":
                remote.event(RELAY_READY)
                remote.connect("mmr1.friend")
                remote.event(dict(type="connecting", peer=FRIEND))
                remote.event(dict(type="connected", peer=FRIEND))
                self.assertTrue(remote.send("draft"))
            remote.event(dict(type="error", code=code))
            remote.event(dict(type="stopped"))
            self.assertEqual(remote.state, "stopped")
            self.assertEqual(remote.notice, chat.ERRORS[code])
            self.assertFalse(remote.own_id or remote.messages or remote.invite or remote.relay or remote.peer)

    def test_refuse_wrong_or_unsolicited_peer_and_wrong_bind(self):
        self.c.event(dict(type="incoming", peer=FRIEND))
        with self.assertRaises(ValueError):
            self.c.event(dict(type="connected", peer=FRIEND))
        self.c.respond(FRIEND, True)
        with self.assertRaises(ValueError):
            self.c.event(dict(type="connected", peer=SELF))
        for bad in ("", "a" * 63, "X" * 64, "<b>not an ID</b>", None):
            with self.assertRaises(ValueError):
                chat.identifier(bad)
        with self.assertRaises(ValueError):
            chat.Chat(self.send, IP).event(dict(READY, addr="10.77.0.99:3344"))

    def test_decline_and_reuse_invite(self):
        self.c.event(dict(type="incoming", peer=FRIEND))
        self.c.respond(FRIEND, False)
        self.send.assert_called_once_with({"type": "decline", "peer": FRIEND})
        self.c.event(dict(type="disconnected", reason="declined"))
        self.assertEqual(self.c.invite, READY["invite"])
        self.outgoing()
        self.c.send("first")
        self.c.disconnect()
        self.assertFalse(self.c.messages)
        self.send.assert_called_with({"type": "disconnect"})
        self.c.event(dict(type="disconnected", reason="ended"))
        self.outgoing()
        self.c.send("second")
        self.c.event(dict(type="delivered", tag=1))
        self.assertEqual(self.c.messages[0].tag, 2)
        self.assertFalse(self.c.messages[0].delivered)

    def test_plain_text_and_matching_receipts(self):
        self.outgoing()
        text = '<a href="example">literal</a>\r\nសួស្តី\t🙂'
        self.assertTrue(self.c.send(text))
        self.send.assert_called_with(dict(type="send", text=text.replace("\r\n", "\n"), tag=1))
        self.c.event(dict(type="message", peer=FRIEND, text="reply", tag=1))
        self.c.event(dict(type="message", peer=SELF, text="stranger", tag=2))
        self.assertEqual(len(self.c.messages), 2)
        for tag in ("1", True, 2):
            self.c.event(dict(type="delivered", tag=tag))
        self.assertFalse(self.c.messages[0].delivered)
        self.c.event(dict(type="delivered", tag=1))
        self.assertTrue(self.c.messages[0].delivered)
        self.assertFalse(self.c.messages[1].delivered)
        self.c.event({"type": "stopped"})
        self.assertFalse(self.c.messages or self.c.invite or self.c.peer or self.c.own_id)

    def test_text_and_invite_limits(self):
        self.assertEqual(chat.invite_text("a" * 256), "a" * 256)
        for invite in (" ", "a" * 257, "bad\ninvite", "á", "x\x00"):
            with self.assertRaises(ValueError):
                self.c.connect(invite)
        self.outgoing()
        for text in ("", " \t\n", "x\r", "x\x00", "x\x7f", "x\x85", "x\ud800", "🙂" * 1024 + "x"):
            self.assertFalse(self.c.send(text))
        self.assertTrue(self.c.send("🙂" * 1024))
        self.c.next_tag = 2147483647
        self.assertTrue(self.c.send("last"))
        self.assertFalse(self.c.send("overflow"))

    def test_bounded_memory_and_delivery_backpressure(self):
        self.outgoing()
        for _ in range(32):
            self.assertTrue(self.c.send("pending"))
        self.assertFalse(self.c.send("hold"))
        for tag in range(1, 106):
            self.c.event(dict(type="message", peer=FRIEND, text="received", tag=tag))
        self.assertEqual(len(self.c.messages), 100)
        self.c.event(dict(type="delivered", tag=1))
        self.assertFalse(self.c.notice)
        self.assertTrue(self.c.send("resumed"))
        self.c.event(dict(type="disconnected", reason="lost"))
        self.assertFalse(self.c.messages or self.c.pending)

    def test_recover_validation_errors_but_stop_on_start_failure(self):
        self.c.connect("bad")
        self.c.event(dict(type="error", code="invalid_invite"))
        self.assertEqual(self.c.state, "ready")
        self.c.event(dict(type="error", code="do not display this"))
        self.assertNotIn("do not display", self.c.notice)
        self.c.connect("retry")
        self.c.disconnect()
        self.c.event(dict(type="disconnected", reason="cancelled"))
        self.assertEqual(self.c.state, "ready")
        failed = chat.Chat(self.send, IP)
        failed.event(dict(type="error", code="identity_failed"))
        self.assertEqual(failed.state, "stopped")


if __name__ == "__main__":
    unittest.main()
