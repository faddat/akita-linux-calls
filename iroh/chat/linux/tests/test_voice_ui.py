# SPDX-License-Identifier: GPL-2.0-only
"""Drive the actual GTK callbacks against mock widgets and a mock endpoint."""

import importlib.util
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, Mock, patch


LINUX = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(LINUX / "tests"), str(LINUX)]
from test_voice_lab import IP, PEER, SESSION, event, frame  # noqa: E402


class Application:
    def __init__(self, application_id):
        self.application_id = application_id

    def quit(self):
        self.do_shutdown()

    def do_shutdown(self):
        pass


class VoiceUiTests(unittest.TestCase):
    def setUp(self):
        self.buttons, self.labels = {}, []
        self.gtk = gtk = MagicMock()
        gtk.Application = Application
        gtk.Label.side_effect = self.label
        gtk.Button.side_effect = self.button
        gtk.ComboBoxText.return_value.get_active_id.return_value = IP
        adjustment = gtk.ScrolledWindow.return_value.get_vadjustment.return_value
        adjustment.get_upper.return_value = adjustment.get_page_size.return_value = 120
        adjustment.get_value.return_value = 0
        self.window = gtk.ApplicationWindow.return_value
        self.window.is_active.return_value = self.window.get_mapped.return_value = True
        self.glib = MagicMock()
        repository = SimpleNamespace(Gdk=MagicMock(), GdkPixbuf=MagicMock(), Gtk=gtk,
                                     GLib=self.glib, Pango=MagicMock())
        spec = importlib.util.spec_from_file_location("voice_test_app", LINUX / "app.py")
        self.ui = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {"gi": Mock(), "gi.repository": repository}), \
                patch.object(sys, "path", sys.path[:]):
            spec.loader.exec_module(self.ui)
        self.ui.preview_pair = None
        self.options = SimpleNamespace(helper="/test/mm-chat", loopback=False, voice=True, headset_card=None)
        self.factory = Mock()
        self.audio = self.factory.return_value
        self.audio.capture.return_value = None
        self.endpoint = self.enterContext(patch.object(self.ui.chat, "Endpoint"))
        self.child = self.endpoint.return_value
        self.enterContext(patch.object(self.ui.chat.os, "access", return_value=False))
        self.enterContext(patch.object(self.ui.chat, "local_addresses", return_value=[(IP, "eth0")]))
        self.app = self.ui.MobileChat(self.options, audio_factory=self.factory, audio_name="Synthetic audio")
        self.app.do_activate()

    def label(self, label, **kwargs):
        self.labels.append(label)
        return MagicMock()

    def button(self, label):
        widget = MagicMock()
        widget.connect.side_effect = lambda signal, fn: setattr(widget, signal, lambda: fn(widget))
        self.buttons[label] = widget
        return widget

    def receive(self, *events):
        self.child.events.return_value = list(events)
        self.assertTrue(self.app.poll())

    def connect(self):
        self.buttons["Start sharing"].clicked()
        self.endpoint.assert_called_once_with(self.options.helper, IP, voice=True)
        self.receive(dict(type="ready", id="ba" * 32, addr=IP + ":5711", invite="mm1.test"))
        self.receive(dict(type="incoming", peer=PEER))
        self.buttons["Accept"].clicked()
        self.receive(dict(type="connected", peer=PEER))
        self.assertNotIn("Call", self.buttons)
        self.receive(event("ready", 0))
        self.factory.assert_not_called()

    def active(self):
        self.connect()
        self.buttons["Call"].clicked()
        self.child.send.assert_called_with(dict(type="voice_call", session=SESSION))
        self.receive(event("dialing"))
        self.factory.assert_not_called()
        self.receive(event("active"))
        self.audio.start.assert_called_once_with()

    def test_local_voice_does_not_change_chat_or_record_audio_in_history(self):
        self.assertEqual(self.glib.timeout_add.call_args.args[0], 15)
        self.assertTrue(any("No emergency calls" in text for text in self.labels))
        self.active()
        self.receive(frame(), dict(type="message", peer=PEER, tag=3, text="Hello"))
        self.audio.receive.assert_called_once()
        self.assertEqual([m.text for m in self.app.chat.messages], ["Hello"])
        self.assertTrue(self.app.perform(self.app.chat.send, "Reply"))
        self.receive(dict(type="delivered", tag=1))
        self.assertTrue(self.app.chat.messages[-1].delivered)
        self.buttons["Mute"].clicked()
        self.audio.mute.assert_called_with(True)
        self.receive(event("active", muted=True))
        self.buttons["Unmute"].clicked()
        self.audio.mute.assert_called_with(True)
        self.receive(event("active"))
        self.audio.mute.assert_called_with(False)
        self.buttons["End call"].clicked()
        self.audio.stop.assert_called_once_with()
        self.receive(event("ended"), event("ready", 0))
        self.assertEqual(self.app.page, "connected")
        self.child.stop.assert_not_called()

    def test_ringing_decline_stale_answer_and_explicit_answer(self):
        self.connect()
        self.receive(event("ringing"))
        old_answer = self.buttons["Answer"]
        self.buttons["Decline"].clicked()
        self.child.send.assert_called_with(dict(type="voice_end", session=SESSION, call=7))
        self.receive(event("ended"), event("ready", 0), event("ringing", 9))
        old_answer.clicked()
        self.assertEqual(self.app.voice.state, "ringing")
        self.buttons["Answer"].clicked()
        self.child.send.assert_called_with(dict(type="voice_accept", session=SESSION, call=9))
        self.factory.assert_not_called()
        self.receive(event("active", 9))
        self.audio.start.assert_called_once_with()
        self.buttons["×"].clicked()
        self.audio.stop.assert_called_once_with()
        self.child.stop.assert_called_once_with()

    def test_unmap_stops_audio_and_no_reactivation_after_focus_returns(self):
        self.active()
        self.window.get_mapped.return_value = False
        signals = {c.args[0]: c.args[1] for c in self.window.connect.call_args_list}
        signals["unmap"](self.window)
        self.audio.stop.assert_called_once_with()
        self.child.send.assert_called_with(dict(type="voice_end", session=SESSION, call=7))
        self.window.get_mapped.return_value = True
        signals["notify::is-active"](self.window)
        self.receive(event("active"), frame())
        self.factory.assert_called_once_with()
        self.audio.receive.assert_not_called()

    def test_silence_hint_is_cleared_only_by_valid_audio_and_never_ends_call(self):
        self.active()
        self.app.voice.received_at -= 5.1
        self.receive(dict(frame(), expires_ns=1))
        self.assertTrue(self.app.voice.silent)
        self.assertIn("No incoming audio · They may be muted", self.labels)
        self.labels.clear()
        self.receive(frame())
        self.assertFalse(self.app.voice.silent)
        self.assertNotIn("No incoming audio · They may be muted", self.labels)
        self.assertEqual(self.app.voice.state, "active")
        self.audio.stop.assert_not_called()

    def test_focus_loss_and_failed_hangup_stop_helper(self):
        self.active()
        self.child.send.side_effect = OSError
        self.window.is_active.return_value = False
        self.app.focus_changed()
        self.audio.stop.assert_called_once_with()
        self.child.stop.assert_called_once_with()
        self.assertIsNone(self.app.voice)
        self.assertEqual(self.app.page, "setup")

    def test_chat_disconnect_stops_before_any_more_frames(self):
        self.active()
        self.app.top_action()
        self.audio.stop.assert_called_once_with()
        self.child.send.assert_called_with(dict(type="disconnect"))
        self.receive(frame(), dict(type="disconnected", reason="ended"))
        self.assertEqual(self.app.page, "ready")
        self.audio.receive.assert_not_called()

    def test_lost_helper_stops_immediately(self):
        self.active()
        self.receive(dict(type="stopped"))
        self.audio.stop.assert_called_once_with()
        self.child.stop.assert_called_once_with()
        self.assertEqual(self.app.page, "setup")

    def test_relay_never_gets_voice(self):
        self.app.setup_profile(MagicMock(), True)
        self.buttons["Start via relay"].clicked()
        self.endpoint.assert_called_once_with(self.options.helper, relay=True)
        self.receive(dict(type="ready", id="ba" * 32, relay="example.test", profile="relay", invite="mmr1.test"))
        self.receive(dict(type="incoming", peer=PEER))
        self.buttons["Accept"].clicked()
        self.receive(dict(type="connected", peer=PEER), event("ready", 0), event("ringing"))
        self.assertIsNone(self.app.voice)
        self.assertNotIn("Call", self.buttons)
        self.factory.assert_not_called()

    def test_default_compact_does_not_require_lab_modules(self):
        with patch.dict(sys.modules, {"voice_alsa": None, "voice_lab": None}):
            self.options.voice = False
            self.app = self.ui.MobileChat(self.options)
            self.app.do_activate()
            self.buttons["Start sharing"].clicked()
            self.endpoint.assert_called_once_with(self.options.helper, IP)
            self.assertEqual(self.glib.timeout_add.call_args.args[0], 80)
            self.assertEqual(self.app.application_id, "org.manjaro.MobileChat")


if __name__ == "__main__":
    unittest.main()
