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


RELAY_READY = dict(type="ready", id="ba" * 32, relay="example.test", profile="relay", invite="mmr1.test")
PEER_READY = dict(RELAY_READY, profile="peer", invite="mmp1.test")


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
        gtk.CheckButton.side_effect = self.check_button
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
        self.app = self.ui.MobileChat(self.options, audio_factory=self.factory,
                                      audio_name="USB headset · card 3", relay_headset=True)
        self.app.do_activate()

    @staticmethod
    def check_button():
        widget = MagicMock(selected=False)
        signals = {}

        def select(value):
            if widget.selected != value:
                widget.selected = value
                if "toggled" in signals:
                    signals["toggled"](widget)

        widget.connect.side_effect = lambda name, callback: signals.update({name: callback})
        widget.set_active.side_effect = select
        widget.get_active.side_effect = lambda: widget.selected
        return widget

    def label(self, label, **kwargs):
        self.labels.append(label)
        widget = MagicMock(text=label)
        widget.set_text.side_effect = lambda text: setattr(widget, "text", text)
        widget.get_text.side_effect = lambda: widget.text
        return widget

    def button(self, label):
        widget = MagicMock(title=label)
        widget.set_label.side_effect = lambda text: setattr(widget, "title", text)
        widget.get_label.side_effect = lambda: widget.title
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

    def test_dial_after_a_queued_ring_and_cancel_ends_the_unclaimed_call(self):
        self.connect()
        self.buttons["Call"].clicked()
        self.child.send.assert_called_with(dict(type="voice_call", session=SESSION))
        # The core has already returned to ready when it receives Call.
        # GTK sees a competing ring first and discards its outgoing intent.
        self.receive(event("ringing", 2), event("ended", 2), event("ready", 0),
                     event("dialing", 1), event("active", 1))
        self.child.send.assert_called_with(dict(type="voice_end", session=SESSION, call=1))
        self.assertEqual(self.app.voice.state, "ending")
        self.factory.assert_not_called()
        self.receive(event("ended", 1), event("ready", 0))
        self.assertEqual(self.app.voice.state, "ready")
        self.buttons["Call"].clicked()
        self.receive(event("dialing", 3), event("active", 3))
        self.audio.start.assert_called_once_with()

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

    def test_relay_defaults_to_text_even_with_voice_build_and_headset(self):
        self.gtk.CheckButton.assert_not_called()
        self.app.setup_profile(MagicMock(), True)
        self.assertIs(self.app.peer_option.get_active(), False)
        self.assertIs(self.app.relay_option.get_active(), False)
        self.assertIn("Allow test calls over relay", self.labels)
        for phrase in ("development service", "IP address", "endpoint ID", "timing", "packet sizes",
                       "encrypted end to end", "Data charges", "Both people must opt in", "Call or Answer"):
            self.assertIn(phrase, " ".join(self.labels))
        self.endpoint.assert_not_called()
        self.buttons["Start via relay"].clicked()
        self.endpoint.assert_called_once_with(self.options.helper, relay=True)
        self.receive(RELAY_READY)
        self.receive(dict(type="incoming", peer=PEER))
        self.buttons["Accept"].clicked()
        self.receive(dict(type="connected", peer=PEER), event("ready", 0), event("ringing"))
        self.assertIsNone(self.app.voice)
        self.assertNotIn("Call", self.buttons)
        self.factory.assert_not_called()

    def opt_into_peer(self):
        self.app.setup_profile(MagicMock(), True)
        self.assertIn("Try a direct connection", self.labels)
        self.assertIs(self.app.peer_option.get_active(), False)
        primary = self.buttons["Start via relay"]
        self.app.peer_option.set_active(True)
        self.assertEqual(primary.get_label(), "Start with direct option")
        return primary

    def test_peer_text_switch_and_stale_start_never_reuse_consent(self):
        self.options.voice = False
        self.app = self.ui.MobileChat(self.options)
        self.app.do_activate()
        self.assertIsNone(self.app.peer_option)
        old = self.opt_into_peer()
        choice = self.app.peer_option
        self.app.setup_profile(MagicMock(), False)
        self.assertIsNone(self.app.peer_option)
        self.assertIs(choice.get_active(), False)
        old.clicked()
        primary = self.opt_into_peer()
        old.clicked()
        self.endpoint.assert_not_called()
        self.app.peer_option.set_active(False)
        self.assertEqual(primary.get_label(), "Start via relay")
        self.app.peer_option.set_active(True)
        primary.clicked()
        self.endpoint.assert_called_once_with(self.options.helper, peer=True)
        self.app.top_action()
        self.assertIsNone(self.app.peer_option)
        self.app.setup_profile(MagicMock(), True)
        self.assertIs(self.app.peer_option.get_active(), False)

    def test_switching_between_peer_and_relay_requires_fresh_call_consent(self):
        self.app.setup_profile(MagicMock(), True)
        primary = self.buttons["Start via relay"]
        calls, direct = self.app.relay_option, self.app.peer_option
        for checked, title in ((True, "Allow Internet test calls"), (False, "Allow test calls over relay")):
            calls.set_active(True)
            direct.set_active(checked)
            self.assertIs(calls.get_active(), False)
            calls.get_child().set_text.assert_called_with(title)
            calls.get_accessible().set_name.assert_called_with(title)
            self.assertIn("Select calls again", self.app.notice.get_text())
        self.endpoint.assert_not_called()
        primary.clicked()
        self.endpoint.assert_called_once_with(self.options.helper, relay=True)

    def test_peer_paste_and_connect_refuse_other_modes_and_never_start_preview_exchange(self):
        preview = self.ui.preview_pair = Mock()
        self.opt_into_peer().clicked()
        self.receive(PEER_READY)
        self.assertEqual(self.app.page, "ready")
        self.assertNotIn("Exchange preview invites", self.buttons)
        entry = self.app.entry
        entry.get_text.return_value = ""
        entry.set_text.side_effect = lambda text: setattr(entry.get_text, "return_value", text)
        self.app.toggle_exchange()
        preview.available.assert_not_called()
        preview.Exchange.assert_not_called()
        clipboard = self.gtk.Clipboard.get.return_value
        for wrong in ("mm1.local", "mmr1.other"):
            self.buttons["Paste"].clicked()
            clipboard.request_text.call_args.args[0](clipboard, wrong)
            self.assertEqual(entry.get_text(), "")
            self.assertIn("same mode", self.app.notice.get_text())
            entry.set_text(wrong)
            self.buttons["Connect"].clicked()
            self.assertEqual(self.app.page, "ready")
            self.child.send.assert_not_called()
        self.buttons["Paste"].clicked()
        clipboard.request_text.call_args.args[0](clipboard, " mmp1.other\n")
        self.assertEqual(entry.get_text(), "mmp1.other")
        self.child.send.assert_not_called()
        self.buttons["Connect"].clicked()
        self.child.send.assert_called_once_with(dict(type="connect", invite="mmp1.other"))

    def test_peer_start_shares_internet_timeout_and_never_retries_on_lan(self):
        self.opt_into_peer().clicked()
        self.app.chat.started -= 16
        self.receive()
        self.assertEqual(self.app.page, "starting")
        self.app.chat.started -= 16
        self.receive()
        self.assertEqual(self.app.page, "setup")
        self.assertIsNone(self.app.peer_option)
        self.assertEqual(self.app.notice.get_text(), self.ui.chat.ERRORS["relay_unavailable"])
        self.child.stop.assert_called_once_with()
        self.endpoint.assert_called_once_with(self.options.helper, peer=True)

    def test_peer_without_call_consent_stays_text_only_and_displays_only_current_route(self):
        primary = self.opt_into_peer()
        self.assertIs(self.app.relay_option.get_active(), False)
        self.endpoint.assert_not_called()
        primary.clicked()
        self.endpoint.assert_called_once_with(self.options.helper, peer=True)
        self.assertFalse(self.app.relay_voice)
        self.assertEqual(self.app.mode.get_text(), "Internet · Peer")
        self.receive(PEER_READY, dict(type="incoming", peer=PEER))
        self.buttons["Accept"].clicked()
        self.receive(dict(type="connected", peer=PEER), event("ready", 0), event("ringing"))
        self.assertIsNone(self.app.voice)
        self.assertNotIn("Call", self.buttons)
        self.assertEqual(self.app.route_label.get_text(), "Checking connection…")
        for route, text in (("relay", "Via Internet relay"), ("direct", "Direct connection"),
                            ("checking", "Checking connection…")):
            self.receive(dict(type="path", peer=PEER, route=route))
            self.assertEqual(self.app.route_label.get_text(), text)
            self.receive(dict(type="path", peer="de" * 32, route="direct"))
            self.assertEqual(self.app.route_label.get_text(), text)
        self.receive(dict(type="disconnected", reason="lost"), dict(type="path", peer=PEER, route="direct"))
        self.assertEqual(self.app.page, "ready")
        self.assertIsNone(self.app.route_label)
        self.factory.assert_not_called()

    def test_peer_calls_require_both_consents_and_route_changes_do_not_reopen_audio(self):
        primary = self.opt_into_peer()
        self.app.relay_option.set_active(True)
        primary.clicked()
        self.endpoint.assert_called_once_with(self.options.helper, peer=True, relay_voice=True)
        self.assertEqual(self.app.mode.get_text(), "Peer · Test calls")
        self.assertTrue(self.app.relay_voice)
        self.receive(PEER_READY, dict(type="incoming", peer=PEER))
        self.buttons["Accept"].clicked()
        self.receive(dict(type="connected", peer=PEER), event("ready", 0), event("ringing"))
        self.buttons["Answer"].clicked()
        self.factory.assert_not_called()
        self.receive(event("active"))
        for route in ("direct", "checking", "relay"):
            self.receive(dict(type="path", peer=PEER, route=route))
            self.assertEqual(self.app.voice.state, "active")
        self.factory.assert_called_once_with()
        self.audio.start.assert_called_once_with()
        self.audio.stop.assert_not_called()
        self.receive(dict(type="error", code="relay_lost"))
        self.audio.stop.assert_called_once_with()
        self.assertEqual(self.app.page, "setup")
        self.assertFalse(self.app.relay_voice)
        self.assertIsNone(self.app.route_label)
        self.app.setup_profile(MagicMock(), True)
        self.assertIs(self.app.relay_option.get_active(), False)
        self.assertIs(self.app.peer_option.get_active(), False)

    def test_failed_peer_start_resets_both_options_without_automatic_fallback(self):
        primary = self.opt_into_peer()
        self.app.relay_option.set_active(True)
        self.endpoint.side_effect = OSError("fixture")
        primary.clicked()
        self.endpoint.assert_called_once_with(self.options.helper, peer=True, relay_voice=True)
        self.assertFalse(self.app.relay_voice)
        self.assertIs(self.app.peer_option.get_active(), False)
        self.assertIs(self.app.relay_option.get_active(), False)
        self.assertEqual(primary.get_label(), "Start via relay")
        self.endpoint.side_effect = None
        primary.clicked()
        self.endpoint.assert_called_with(self.options.helper, relay=True)
        self.assertEqual(self.endpoint.call_count, 2)

    def test_incompatible_peer_helper_stops_once_without_retry(self):
        self.opt_into_peer().clicked()
        self.receive(dict(type="error", code="invalid_command"))
        self.endpoint.assert_called_once_with(self.options.helper, peer=True)
        self.child.stop.assert_called_once_with()
        self.assertEqual(self.app.page, "setup")
        self.assertIn("helper version", self.app.notice.get_text())
        self.assertIsNone(self.app.peer_option)

    def test_relay_answer_needs_separate_consent_and_relay_loss_clears_it(self):
        self.app.setup_profile(MagicMock(), True)
        self.app.relay_option.set_active(True)
        self.endpoint.assert_not_called()
        self.buttons["Start via relay"].clicked()
        self.endpoint.assert_called_once_with(self.options.helper, relay=True, relay_voice=True)
        self.assertTrue(self.app.relay_voice)
        self.receive(RELAY_READY, dict(type="incoming", peer=PEER))
        self.buttons["Accept"].clicked()
        self.receive(dict(type="connected", peer=PEER), event("ready", 0), event("ringing"))
        self.factory.assert_not_called()
        self.buttons["Answer"].clicked()
        self.child.send.assert_called_with(dict(type="voice_accept", session=SESSION, call=7))
        self.factory.assert_not_called()
        self.receive(event("active"))
        self.audio.start.assert_called_once_with()
        self.receive(dict(type="error", code="relay_lost"))
        self.audio.stop.assert_called_once_with()
        self.child.stop.assert_called_once_with()
        self.assertFalse(self.app.relay_voice)
        self.assertEqual(self.app.page, "setup")
        self.app.setup_profile(MagicMock(), True)
        self.assertIs(self.app.relay_option.get_active(), False)

    def test_relay_switching_or_unchecking_never_reuses_a_grant(self):
        self.app.setup_profile(MagicMock(), True)
        old, stale = self.app.relay_option, self.buttons["Start via relay"]
        old.set_active(True)
        self.app.setup_profile(MagicMock(), False)
        self.assertIs(old.get_active(), False)
        stale.clicked()
        self.app.setup_profile(MagicMock(), True)
        choice = self.app.relay_option
        self.assertIs(choice.get_active(), False)
        choice.set_active(True)
        stale.clicked()
        self.endpoint.assert_not_called()
        choice.set_active(False)
        self.buttons["Start via relay"].clicked()
        self.endpoint.assert_called_once_with(self.options.helper, relay=True)

    def test_failed_relay_launch_and_stop_reset_the_checkbox(self):
        self.app.setup_profile(MagicMock(), True)
        choice = self.app.relay_option
        choice.set_active(True)
        self.endpoint.side_effect = OSError("fixture")
        self.buttons["Start via relay"].clicked()
        self.assertIs(choice.get_active(), False)
        self.assertFalse(self.app.relay_voice)
        self.endpoint.side_effect = None
        self.buttons["Start via relay"].clicked()
        self.endpoint.assert_called_with(self.options.helper, relay=True)
        self.app.stop()
        self.app.setup_profile(MagicMock(), True)
        self.app.relay_option.set_active(True)
        self.buttons["Start via relay"].clicked()
        self.assertTrue(self.app.relay_voice)
        self.app.top_action()
        self.assertFalse(self.app.relay_voice)
        self.app.setup_profile(MagicMock(), True)
        self.assertIs(self.app.relay_option.get_active(), False)

    def test_incompatible_helper_never_retries_or_falls_back_automatically(self):
        self.app.setup_profile(MagicMock(), True)
        self.app.relay_option.set_active(True)
        self.buttons["Start via relay"].clicked()
        self.receive(dict(type="error", code="invalid_start"))
        self.endpoint.assert_called_once_with(self.options.helper, relay=True, relay_voice=True)
        self.child.stop.assert_called_once_with()
        self.app.notice.set_text.assert_called_with(
            "Could not start with these relay settings. Check the helper version and try again."
        )
        self.assertEqual(self.app.page, "setup")
        self.assertFalse(self.app.relay_voice)
        self.app.setup_profile(MagicMock(), True)
        self.assertIs(self.app.relay_option.get_active(), False)
        self.factory.assert_not_called()

    def test_relay_call_and_foreground_loss_use_the_local_voice_controls(self):
        self.app.setup_profile(MagicMock(), True)
        self.app.relay_option.set_active(True)
        self.buttons["Start via relay"].clicked()
        self.receive(RELAY_READY, dict(type="incoming", peer=PEER))
        self.buttons["Accept"].clicked()
        self.receive(dict(type="connected", peer=PEER), event("ready", 0))
        self.buttons["Call"].clicked()
        self.child.send.assert_called_with(dict(type="voice_call", session=SESSION))
        self.receive(event("dialing"))
        self.factory.assert_not_called()
        self.receive(event("active"))
        self.audio.start.assert_called_once_with()
        self.window.is_active.return_value = False
        self.app.focus_changed()
        self.audio.stop.assert_called_once_with()
        self.child.send.assert_called_with(dict(type="voice_end", session=SESSION, call=7))
        self.receive(event("ended"), event("ready", 0))
        self.assertEqual(self.app.page, "connected")
        self.buttons["×"].clicked()
        self.assertFalse(self.app.relay_voice)

    def test_injected_audio_and_loopback_have_no_relay_call_control(self):
        for loopback in (False, True):
            self.options.loopback = loopback
            app = self.ui.MobileChat(self.options, audio_factory=self.factory, relay_headset=loopback)
            app.do_activate()
            app.setup_profile(MagicMock(), True)
            self.assertIsNone(app.relay_option)
            self.assertIsNone(app.peer_option)
        self.gtk.CheckButton.assert_not_called()
        self.endpoint.assert_not_called()

    def test_only_desktop_headset_selection_grants_relay_capability(self):
        headset = Mock(return_value=(self.factory, "USB headset · card 3"))
        with patch.dict(sys.modules, {"voice_alsa": SimpleNamespace(headset=headset)}), \
                patch("voice_lab.supported", return_value=True), patch.object(self.ui, "os"), \
                patch.object(self.ui, "resource"), patch.object(self.ui, "MobileChat") as mobile:
            self.ui.run(self.options, audio_factory=self.factory)
            headset.assert_not_called()
            self.assertIs(mobile.call_args.kwargs["relay_headset"], False)
            self.ui.run(self.options)
            headset.assert_called_once_with(None)
            self.assertIs(mobile.call_args.kwargs["relay_headset"], True)
            headset.side_effect = OSError
            mobile.reset_mock()
            with self.assertRaises(SystemExit):
                self.ui.run(self.options)
            mobile.assert_not_called()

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
