# SPDX-License-Identifier: GPL-2.0-only
"""Three sharing modes, one synthetic conversation. No helper, files or network."""

from pathlib import Path
import queue
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import chat  # noqa: E402


IP = "10.77.0.1"
OWN, FRIEND, OTHER = "ab" * 32, "cd" * 32, "ef" * 32
OPTIONS = {"lan": {"address": IP}, "relay": {"relay": True}, "peer": {"peer": True}}
READY = {
    "lan": dict(type="ready", id=OWN, addr=IP + ":3210", invite="mm1.test"),
    "relay": dict(type="ready", id=OWN, relay="node.example.", profile="relay", invite="mmr1.example"),
    "peer": dict(type="ready", id=OWN, relay="node.example.", profile="peer", invite="mmp1.example-A_2"),
}


class StartTests(unittest.TestCase):
    def setUp(self):
        self.directory = self.enterContext(patch.object(chat, "identity_dir", return_value="/test/internet"))
        self.spawn = self.enterContext(patch.object(chat.subprocess, "Popen"))
        self.enterContext(patch.object(chat.threading, "Thread"))

    def test_peer_text_shares_relay_identity_without_enabling_voice(self):
        with patch.dict(sys.modules, {"voice_lab": None}):
            endpoint = chat.Endpoint("/helper", peer=True)
            self.directory.assert_called_once_with(relay=True)
            self.assertIs(endpoint.voice_enabled, False)
            self.assertEqual(endpoint.outbox.get_nowait(), dict(type="start", dir="/test/internet", profile="peer"))
            with self.assertRaises(queue.Empty):
                endpoint.outbox.get_nowait()
            endpoint.stop()

    def test_invalid_mode_combinations_fail_before_identity_or_process_creation(self):
        for options in (dict(peer=True, relay=True), dict(peer=True, address=IP),
                        dict(peer=1), dict(peer="yes")):
            with self.subTest(options=options):
                with self.assertRaises(ValueError):
                    chat.Chat(Mock(), **options)
                with self.assertRaises(ValueError):
                    chat.Endpoint("/helper", **options)
        for options in (dict(peer=True, voice=True), dict(peer=True, relay_voice=1),
                        dict(peer=True, relay_voice="true"), dict(peer=True, relay=True, relay_voice=True)):
            with self.subTest(options=options), self.assertRaises(ValueError):
                chat.Endpoint("/helper", **options)
        self.directory.assert_not_called()
        self.spawn.assert_not_called()


class PeerModeTests(unittest.TestCase):
    def setUp(self):
        self.send = Mock()

    def ready(self, profile="peer"):
        model = chat.Chat(self.send, **OPTIONS[profile])
        model.event(READY[profile])
        self.assertEqual(model.state, "ready")
        self.assertIs(model.internet, profile != "lan")
        self.assertIs(model.peer_mode, profile == "peer")
        self.assertIs(model.relay_mode, profile == "relay")
        self.assertEqual(model.route, "")
        return model

    def connected(self, profile="peer"):
        model = self.ready(profile)
        model.event(dict(type="incoming", peer=FRIEND))
        model.respond(FRIEND, True)
        model.event(dict(type="connected", peer=FRIEND))
        return model

    def test_each_profile_refuses_crossed_ready_and_connect(self):
        for profile in OPTIONS:
            model = self.ready(profile)
            for other in OPTIONS.keys() - {profile}:
                with self.subTest(profile=profile, other=other):
                    for invalid in (READY[other], dict(READY[profile], invite=READY[other]["invite"])):
                        fresh = chat.Chat(self.send, **OPTIONS[profile])
                        with self.assertRaises(ValueError):
                            fresh.event(invalid)
                        self.assertEqual(fresh.state, "starting")
                        self.assertFalse(fresh.own_id or fresh.relay or fresh.invite or fresh.addr)
                    with self.assertRaises(ValueError):
                        model.connect(READY[other]["invite"])
                    self.assertEqual(model.state, "ready")
        self.send.assert_not_called()

    def test_peer_ready_requires_profile_hostname_and_no_local_address(self):
        event = READY["peer"]
        for bad in (dict(event, profile="relay"), {k: v for k, v in event.items() if k != "profile"},
                    dict(event, addr=IP + ":3210"), dict(event, relay="https://node.example"),
                    dict(event, relay=None), dict(event, invite="mmp1.")):
            model = chat.Chat(self.send, peer=True)
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                model.event(bad)
            self.assertEqual(model.state, "starting")
            self.assertFalse(model.own_id or model.relay or model.invite or model.addr)

    def test_peer_invite_must_be_explicit_except_for_mode_neutral_qr_validation(self):
        value = "mmp1.friend-A_2=="
        self.assertEqual(chat.invite_text(value), value)
        self.assertEqual(chat.invite_text(value, peer=True), value)
        for kwargs in (dict(relay=False), dict(peer=False), dict(relay=True), dict(relay=True, peer=True)):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                chat.invite_text(value, **kwargs)
        model = self.ready()
        self.assertEqual((model.relay, model.addr), ("node.example", ""))
        for invalid in (None, "mmp1.", "mmp1.a=b", "mmp1.a===", "mmp1.a/b", "mmp1.a\nb", "mmp1." + "a" * 252):
            with self.assertRaises(ValueError):
                model.connect(invalid)
        self.send.assert_not_called()
        model.connect("  " + value + "\n")
        self.send.assert_called_once_with({"type": "connect", "invite": value})
        self.assertEqual(model.state, "dialing")

    def test_path_requires_active_peer_profile_and_current_connection(self):
        for profile in ("lan", "relay"):
            model = self.connected(profile)
            model.event(dict(type="path", peer=FRIEND, route="direct"))
            self.assertEqual((model.state, model.route), ("connected", ""))
        model = self.ready()
        update = dict(type="path", peer=FRIEND, route="direct")
        for event in (None, dict(type="incoming", peer=FRIEND)):
            if event:
                model.event(event)
            model.event(update)
            self.assertEqual(model.route, "")
        model.respond(FRIEND, True)
        model.event(update)
        self.assertEqual(model.route, "")
        model.event(dict(type="connected", peer=FRIEND))
        self.assertEqual(model.route, "checking")
        self.assertTrue(model.send("fixture"))
        for route in ("relay", "direct", "checking", "direct"):
            model.event(dict(update, route=route))
            self.assertEqual(model.route, route)
        for bad in (dict(update, peer=OTHER, route="relay"), dict(type="path", route="relay"),
                    dict(type="path", peer=FRIEND), dict(update, route="unknown"),
                    dict(update, route=["relay"]), dict(update, route=True)):
            model.event(bad)
            self.assertEqual((model.state, model.route), ("connected", "direct"))
        self.assertEqual([m.text for m in model.messages], ["fixture"])
        self.assertEqual(model.pending, {1})

    def test_disconnect_clears_route_and_ignores_late_updates_across_redial(self):
        model = self.connected()
        old = dict(type="path", peer=FRIEND, route="relay")
        model.event(old)
        model.disconnect()
        self.assertEqual((model.state, model.route), ("closing", ""))
        model.event(old)
        model.event(dict(type="disconnected", reason="ended"))
        model.event(old)
        self.assertEqual((model.state, model.peer, model.route), ("ready", "", ""))
        model.connect("mmp1.other")
        model.event(dict(type="connecting", peer=OTHER))
        model.event(dict(type="path", peer=OTHER, route="direct"))
        self.assertEqual(model.route, "")
        model.event(dict(type="connected", peer=OTHER))
        model.event(old)
        self.assertEqual((model.peer, model.route), (OTHER, "checking"))
        model.event(dict(type="path", peer=OTHER, route="direct"))
        model.event(dict(type="disconnected", reason="lost"))
        self.assertEqual((model.state, model.route), ("ready", ""))

    def test_termination_clears_peer_metadata(self):
        for terminal in (dict(type="stopped"), dict(type="error", code="relay_lost")):
            model = self.connected()
            model.event(dict(type="path", peer=FRIEND, route="direct"))
            model.event(terminal)
            model.event(dict(type="path", peer=FRIEND, route="relay"))
            self.assertEqual(model.state, "stopped")
            self.assertFalse(model.peer or model.route or model.invite or model.relay or model.own_id)


if __name__ == "__main__":
    unittest.main()
