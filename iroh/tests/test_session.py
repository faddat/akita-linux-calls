# SPDX-License-Identifier: GPL-2.0-only
"""Offline Iroh client fixtures. No GTK display, audio devices or sockets."""

import base64
import contextlib
import importlib.util
import io
from pathlib import Path
import select
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch

CLIENT = Path(__file__).resolve().parents[1] / "client"
sys.path.insert(0, str(CLIENT))
from session import Session, Transport, transport_command  # noqa: E402


def encoded(packet):
    return base64.b64encode(packet).decode()


class SessionTest(unittest.TestCase):
    def setUp(self):
        self.now = 0
        self.sent = Mock()
        self.pending = []
        self.voices = []

        def factory(packet, error):
            v = Mock(packet=packet, error=error)
            self.voices.append(v)
            return v

        self.s = Session(self.sent, factory, lambda f, *a: self.pending.append((f, a)),
                         lambda: None, clock=lambda: self.now)

    def flush(self):
        while self.pending:
            f, args = self.pending.pop(0)
            f(*args)

    def control(self, token):
        self.s.event({"type": "control", "data": token})

    def invite(self):
        self.s.event({"type": "ready"})
        self.s.event({"type": "connected", "incoming": True})
        self.control("call")

    def dial(self):
        self.s.event({"type": "ready"})
        self.s.call()
        self.s.event({"type": "connected", "incoming": False})

    def test_outgoing_requires_tap_then_remote_answer(self):
        self.s.call()
        self.s.event({"type": "ready"})
        self.control("call")
        self.control("answer")
        self.sent.assert_not_called()
        self.s.call()
        self.s.call()
        self.control("answer")
        self.assertEqual(self.s.state, "calling")
        self.s.event({"type": "connected", "incoming": False})
        self.s.event({"type": "audio", "data": encoded(b"early")})
        self.s.answer()
        self.assertEqual(self.s.state, "ringing")
        self.assertFalse(self.voices)
        self.assertEqual(self.sent.call_args_list, [call("connect", None), call("control", "call")])
        self.control("answer")
        self.control("answer")
        self.assertEqual(self.s.state, "active")
        self.assertEqual(len(self.voices), 1)
        self.voices[0].start.assert_called_once_with()
        self.voices[0].receive.assert_not_called()

    def test_incoming_requires_invite_then_local_answer(self):
        self.s.event({"type": "ready"})
        self.s.event({"type": "connected", "incoming": True})
        self.s.answer()
        self.assertEqual(self.s.state, "waiting")
        self.control("call")
        self.control("answer")
        self.s.event({"type": "audio", "data": encoded(b"early")})
        self.s.toggle_mute()
        self.s.call()
        self.assertEqual(self.s.state, "incoming")
        self.assertFalse(self.voices)
        self.sent.assert_not_called()
        self.s.answer()
        self.s.answer()
        self.sent.assert_called_once_with("control", "answer")
        self.voices[0].start.assert_called_once_with()

    def test_decline_cancel_busy_and_redial(self):
        self.invite()
        self.s.hangup()
        self.s.answer()
        self.s.call()
        self.assertEqual(self.sent.call_args_list, [call("control", "decline"), call("disconnect", None)])
        self.assertEqual(self.s.state, "ending")
        self.s.event({"type": "disconnected"})
        self.s.call()
        self.s.hangup()
        self.s.event({"type": "connected", "incoming": False})
        self.control("answer")
        self.s.event({"type": "disconnected"})
        for reason in ("decline", "busy", "hangup"):
            self.dial()
            self.control(reason)
            self.assertEqual(self.s.state, "ending")
            self.s.event({"type": "disconnected"})
            self.assertEqual(self.s.state, "idle")
        self.assertFalse(self.voices)

    def test_simultaneous_dial_cannot_bypass_consent(self):
        self.s.event({"type": "ready"})
        self.s.call()
        self.s.event({"type": "connected", "incoming": True})
        self.control("call")
        self.control("answer")
        self.sent.assert_any_call("control", "busy")
        self.assertEqual(self.s.state, "ending")
        self.assertFalse(self.voices)

    def test_audio_packets_and_mute_drain(self):
        self.invite()
        self.s.answer()
        v = self.voices[0]
        v.packet(b"before mute")
        self.s.toggle_mute()
        self.flush()
        self.sent.assert_called_once_with("control", "answer")
        v.packet(b"silence")
        self.flush()
        self.sent.assert_called_with("audio", encoded(b"silence"))
        for payload in (None, {}, "*", "", encoded(bytes(513)), "a" * 685):
            self.s.event({"type": "audio", "data": payload})
        self.s.event({"type": "audio", "data": encoded(bytes(512))})
        v.receive.assert_called_once_with(bytes(512))
        self.s.toggle_mute()
        self.assertEqual(v.mute.call_args_list, [call(True), call(False)])

    def test_worker_backlog_is_bounded(self):
        self.invite()
        self.s.answer()
        self.sent.reset_mock()
        for i in range(100):
            self.voices[0].packet(bytes([i]))
        self.assertEqual(len(self.pending), 1)
        self.flush()
        self.assertEqual(self.sent.call_args_list, [call("audio", encoded(bytes([i]))) for i in range(96, 100)])

    def test_old_workers_cannot_send_or_stop_after_reconnect(self):
        self.dial()
        self.control("answer")
        old = self.voices[0]
        old.packet(b"stale")
        self.s.toggle_mute()
        self.s.hangup()
        old.stop.assert_called_once_with()
        self.sent.assert_has_calls([call("control", "hangup"), call("disconnect", None)])
        self.s.event({"type": "disconnected"})
        self.invite()
        self.s.answer()
        self.sent.reset_mock()
        old.packet(b"stale")
        old.error("old worker")
        self.flush()
        self.sent.assert_not_called()
        self.assertFalse(self.s.muted)
        self.assertEqual(self.s.state, "active")
        self.voices[1].error("current worker")
        self.flush()
        self.voices[1].stop.assert_called_once_with()
        self.assertEqual(self.s.state, "ending")

    def test_heartbeat_answer_timeout_and_lost_peer(self):
        self.dial()
        self.control("ping")
        self.sent.assert_called_with("control", "pong")
        self.now = self.s.PING_INTERVAL
        self.s.tick()
        self.sent.assert_called_with("control", "ping")
        self.control("pong")
        self.now = self.s.RING_SECONDS
        self.s.tick()
        self.s.event({"type": "disconnected"})
        self.assertEqual(self.s.status, "No answer")
        self.invite()
        self.s.answer()
        self.now += self.s.PONG_TIMEOUT
        self.s.tick()
        self.voices[0].stop.assert_called_once_with()
        self.s.event({"type": "disconnected"})
        self.assertEqual(self.s.status, "Connection lost")
        self.assertEqual(self.s.state, "idle")

    def test_live_signaling_cannot_keep_a_dead_audio_path_open(self):
        self.invite()
        self.s.answer()
        self.now += self.s.AUDIO_TIMEOUT
        self.control("pong")
        self.s.tick()
        self.voices[0].stop.assert_called_once_with()
        self.s.event({"type": "disconnected"})
        self.assertEqual(self.s.status, "Audio timed out")

    def test_healthy_active_call_outlives_ring_limit(self):
        self.invite()
        self.s.answer()
        for second in range(1, 61):
            self.now = second
            self.s.event({"type": "audio", "data": encoded(b"packet")})
            self.s.tick()
            if second % self.s.PING_INTERVAL == 0:
                self.sent.assert_called_with("control", "ping")
                self.control("pong")
        self.assertEqual(self.s.state, "active")
        self.control("hangup")
        self.voices[0].stop.assert_called_once_with()
        self.assertEqual(self.s.state, "ending")

    def test_transport_failure_and_recovery(self):
        self.s.event({"type": "ready"})
        self.s.call()
        self.s.event({"type": "error", "data": "connect_failed"})
        self.sent.assert_called_once_with("connect", None)
        self.s.event({"type": "disconnected"})
        self.assertEqual(self.s.state, "idle")
        self.dial()
        self.control("answer")
        self.s.event({"type": "disconnected"})
        self.voices[0].stop.assert_called_once_with()
        self.assertEqual(self.s.state, "idle")
        self.invite()
        self.sent.side_effect = BrokenPipeError()
        self.s.answer()
        self.assertEqual(self.s.state, "error")
        self.assertEqual(len(self.voices), 1)

    def test_connect_and_close_timeouts(self):
        self.s.event({"type": "ready"})
        self.s.call()
        self.now = self.s.deadline
        self.s.tick()
        self.sent.assert_called_with("disconnect", None)
        self.now = self.s.deadline
        self.s.tick()
        self.assertEqual(self.s.state, "error")
        self.sent.reset_mock()
        self.s.call()
        self.control("answer")
        self.sent.assert_not_called()

    def test_touch_actions_and_journal_format(self):
        # Exercise the same render method as Phosh with inert widget stand-ins.
        spec = importlib.util.spec_from_file_location("iroh_ui_fixture", CLIENT / "app.py")
        app = importlib.util.module_from_spec(spec)
        repo = SimpleNamespace(Gtk=SimpleNamespace(Application=object), Gdk=Mock(), GLib=Mock())
        with patch.dict(sys.modules, {"gi": Mock(), "gi.repository": repo, "voice": Mock()}):
            spec.loader.exec_module(app)
        d = object.__new__(app.Dialer)
        d.closing, d.peer, d.other, d.last_state = False, 1, "Bob", None
        d.session = self.s
        self.s.changed = d.render
        for name in ("status", "timer", "window", "dial", "answer", "end", "mute"):
            setattr(d, name, Mock())
        with contextlib.redirect_stdout(io.StringIO()) as log:
            self.invite()
            d.answer.set_visible.assert_called_with(True)
            d.end.set_label.assert_called_with("Decline")
            self.s.answer()
            d.mute.set_visible.assert_called_with(True)
            d.end.set_label.assert_called_with("End call")
            self.s.toggle_mute()
            d.mute.set_label.assert_called_with("Unmute")
            self.s.toggle_mute()
            self.control("hangup")
            self.s.event({"type": "disconnected"})
            d.dial.set_sensitive.assert_called_with(True)
            d.mute.set_visible.assert_called_with(False)
        self.assertEqual(log.getvalue().splitlines(), [
            "AKITA_STATE 1 idle", "AKITA_STATE 1 waiting", "AKITA_STATE 1 incoming",
            "AKITA_STATE 1 active", "AKITA_MUTE 1 1", "AKITA_MUTE 1 0",
            "AKITA_STATE 1 ending", "AKITA_STATE 1 idle",
        ])


class TransportTest(unittest.TestCase):
    def test_only_expected_address_pair_and_public_id(self):
        args = dict(binary="/bin/test", key="/run/key", peer_id="AB" * 32, lab_peer=1,
                    bind="10.77.0.1:7777", peer_addr="10.77.0.2:7777")
        self.assertEqual(transport_command(**args), [
            "/bin/test", "run", "--key", "/run/key", "--peer-id", "ab" * 32,
            "--bind", "10.77.0.1:7777", "--peer-addr", "10.77.0.2:7777",
        ])
        for patch_values in (dict(bind="0.0.0.0:7777"), dict(lab_peer=2), dict(peer_id="g" * 64),
                             dict(peer_addr="10.77.0.2:7778"), dict(peer_addr="8.8.8.8:7777")):
            with self.subTest(patch_values=patch_values), self.assertRaises(ValueError):
                transport_command(**(args | patch_values))

    def test_fragmented_input_and_bounded_lines(self):
        t = object.__new__(Transport)
        t.fd, t.partial = 0, b""
        chunks = [b'{"ty', b'pe":"ready"}\n{"type":"disconnected"}\n', b"x" * 1025]
        with patch("session.os.read", side_effect=chunks):
            self.assertEqual(t.read(), [])
            self.assertEqual(t.read(), [{"type": "ready"}, {"type": "disconnected"}])
            with self.assertRaises(ValueError):
                t.read()

    def test_real_pipes_with_a_local_echo_child(self):
        script = """
import sys
for line in sys.stdin:
    if '"quit"' in line:
        break
    sys.stdout.write(line)
"""
        transport = Transport([sys.executable, "-I", "-B", "-u", "-c", script])
        try:
            for kind, data in (("connect", None), ("control", "answer"), ("audio", encoded(bytes(512)))):
                transport.send(kind, data)
                readable, _, _ = select.select([transport.fd], [], [], 3)
                self.assertTrue(readable)
                wanted = {"type": kind}
                if data is not None:
                    wanted["data"] = data
                self.assertEqual(transport.read(), [wanted])
        finally:
            transport.close()
        self.assertEqual(transport.process.returncode, 0)

    def test_backpressure_drops_audio_and_fails_signaling(self):
        t = object.__new__(Transport)
        t.process = Mock()
        with patch("session.os.write", side_effect=BlockingIOError):
            t.send("audio", encoded(b"frame"))
            with self.assertRaises(BlockingIOError):
                t.send("control", "answer")


if __name__ == "__main__":
    unittest.main()
