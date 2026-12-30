# SPDX-License-Identifier: GPL-2.0-only
"""Drive the Linux GTK callbacks without a display or a network."""

import configparser
from contextlib import redirect_stdout, redirect_stderr
import importlib.util
import io
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, Mock, patch
from xml.etree import ElementTree

LINUX = Path(__file__).resolve().parents[1] / "chat/linux"
APP_ID = "org.manjaro.MobileChat"
IP = "10.77.0.2"
OWN, FRIEND = "a2" * 32, "3b" * 32
READY = dict(type="ready", addr=IP + ":8569", invite="mm1.myinvite", id=OWN)
RELAY_READY = dict(type="ready", profile="relay", relay="relay.example.", invite="mmr1.myinvite", id=OWN)


class Application:
    def __init__(self, application_id):
        self.application_id = application_id

    def quit(self):
        self.do_shutdown()

    def do_shutdown(self):
        pass


class LinuxUITests(unittest.TestCase):
    def setUp(self):
        self.buttons = {}
        self.choices = {}
        self.labels = []
        self.gtk = MagicMock()
        self.gtk.Application = Application
        self.gtk.Button.side_effect = self.button
        self.gtk.RadioButton.new_with_label_from_widget.side_effect = self.choice
        self.gtk.Label.side_effect = self.label
        self.gtk.Entry.side_effect = self.text_widget
        self.gtk.ComboBoxText.return_value.get_active_id.return_value = IP
        self.adjustment = self.gtk.ScrolledWindow.return_value.get_vadjustment.return_value
        self.adjustment.get_upper.return_value = 400
        self.adjustment.get_page_size.return_value = 120
        self.adjustment.get_value.return_value = 280
        repo = SimpleNamespace(Gtk=self.gtk, Gdk=MagicMock(), GdkPixbuf=MagicMock(),
                               GLib=MagicMock(), Pango=MagicMock())
        self.idle_add = repo.GLib.idle_add
        self.loader = repo.GdkPixbuf.PixbufLoader.new_with_type.return_value
        spec = importlib.util.spec_from_file_location("test_linux_chat_ui", LINUX / "app.py")
        ui = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {"gi": Mock(), "gi.repository": repo}), patch.object(sys, "path", sys.path[:]):
            spec.loader.exec_module(ui)
        self.ui = ui
        self.chat = ui.chat
        self.endpoint = self.enterContext(patch.object(ui.chat, "Endpoint"))
        self.child = self.endpoint.return_value
        self.addresses = self.enterContext(patch.object(ui.chat, "local_addresses", return_value=[(IP, "eth1")]))
        self.encoder_available = self.enterContext(patch.object(ui.os, "access", return_value=False))
        self.clipboard = self.gtk.Clipboard.get.return_value
        self.app = ui.MobileChat(SimpleNamespace(loopback=False, helper="/test/bin/mm-chat"))

    @staticmethod
    def text_widget(label="", **kwargs):
        widget = MagicMock(text=label)
        widget.set_text.side_effect = lambda value: setattr(widget, "text", value)
        widget.get_text.side_effect = lambda: widget.text
        return widget

    def label(self, label, **kwargs):
        self.labels.append(label)
        return self.text_widget(label)

    def button(self, label):
        widget = self.text_widget(label)
        widget.connect.side_effect = lambda signal, handler: setattr(widget, signal, lambda: handler(widget))
        self.buttons[label] = widget
        return widget

    def choice(self, group, label):
        widget = self.text_widget(label)
        widget.connect.side_effect = lambda signal, handler: setattr(widget, signal, lambda: handler(widget))
        self.choices[label] = widget
        return widget

    def select_relay(self, selected=True):
        radio = self.choices["Internet relay"]
        radio.get_active.return_value = selected
        radio.toggled()

    def click(self, text):
        self.buttons[text].clicked()

    def receive(self, *events):
        self.child.events.return_value = events
        self.assertTrue(self.app.poll())

    def start(self):
        self.app.do_activate()
        self.endpoint.assert_not_called()
        self.click("Start sharing")
        self.endpoint.assert_called_once_with("/test/bin/mm-chat", IP)
        self.assertEqual(self.app.page, "starting")
        self.receive(READY)
        self.assertEqual(self.app.page, "ready")

    def test_desktop_integration_and_offline_refresh(self):
        desktop = configparser.ConfigParser()
        desktop.read(LINUX / (APP_ID + ".desktop"))
        app = desktop["Desktop Entry"]
        self.assertEqual(self.app.application_id, APP_ID)
        self.assertEqual(app["Exec"], "/usr/bin/python3 -I -B /usr/local/lib/akita/mm-chat/app.py")
        self.assertEqual(Path(app["Icon"]).name, APP_ID + ".svg")
        self.assertTrue(ElementTree.parse(LINUX / Path(app["Icon"]).name).getroot().tag.endswith("svg"))
        self.addresses.return_value = []
        self.app.do_activate()
        self.assertIn("No local address", self.labels)
        self.assertNotIn("Start sharing", self.buttons)
        self.addresses.return_value = [(IP, "eth1")]
        self.click("Refresh addresses")
        self.assertIn("Start sharing", self.buttons)
        self.endpoint.assert_not_called()
        self.endpoint.side_effect = OSError("private detail")
        self.click("Start sharing")
        self.assertNotIn("private detail", self.app.notice.text)
        self.assertEqual(self.app.page, "setup")

    def test_relay_needs_selection_and_separate_start_even_without_lan(self):
        self.addresses.return_value = []
        self.app.do_activate()
        self.choices["Local network"].set_active.assert_called_once_with(True)
        self.assertNotIn("Start via relay", self.buttons)
        self.app.start(relay=True)
        self.select_relay()
        self.assertIn("Both devices need Internet access.", self.labels)
        self.assertIn("Public n0 relay", self.labels)
        self.assertIn("Messages are encrypted end to end.", self.labels)
        self.assertTrue(any("IP address, endpoint ID, message timing and traffic volume" in s for s in self.labels))
        self.addresses.assert_called_once_with(False)
        self.endpoint.assert_not_called()
        old = self.buttons["Start via relay"]
        self.select_relay(False)
        old.clicked()
        self.endpoint.assert_not_called()
        self.select_relay()
        self.click("Start via relay")
        self.endpoint.assert_called_once_with("/test/bin/mm-chat", relay=True)
        self.assertEqual(self.app.mode.text, "Internet relay")
        self.receive(RELAY_READY)
        self.assertIn("Via relay.example", self.labels)
        self.assertEqual(self.app.page, "ready")
        self.click("Copy invite")
        self.clipboard.set_text.assert_called_once_with(RELAY_READY["invite"], -1)
        self.app.top_action()
        self.assertFalse(self.app.relay_setup)
        self.assertEqual(self.app.page, "setup")

    def test_relay_wrong_invite_then_connected_loss_requires_new_start(self):
        self.app.do_activate()
        self.select_relay()
        self.click("Start via relay")
        self.receive(RELAY_READY)
        self.click("Paste")
        self.clipboard.request_text.call_args.args[0](self.clipboard, READY["invite"])
        self.assertEqual(self.app.entry.text, "")
        self.app.entry.set_text(READY["invite"])
        self.click("Connect")
        self.child.send.assert_not_called()
        self.app.entry.set_text(" mmr1.friend ")
        self.click("Connect")
        self.child.send.assert_called_once_with(dict(type="connect", invite="mmr1.friend"))
        self.receive(dict(type="connecting", peer=FRIEND), dict(type="connected", peer=FRIEND))
        self.assertEqual(self.app.mode.text, "Internet relay")
        self.assertEqual(self.app.page, "connected")
        self.receive(dict(type="error", code="relay_lost"), dict(type="stopped"))
        self.assertEqual(self.app.notice.text, self.chat.ERRORS["relay_lost"])
        self.assertFalse(self.app.relay_setup)
        self.assertIsNone(self.app.chat)
        self.assertEqual(self.app.page, "setup")
        self.endpoint.assert_called_once()
        self.child.stop.assert_called_once_with()

    def test_relay_timeout_is_finite_with_no_automatic_retry(self):
        self.app.do_activate()
        self.select_relay()
        self.click("Start via relay")
        self.app.chat.started -= 31
        self.receive()
        self.assertEqual(self.app.notice.text, self.chat.ERRORS["relay_unavailable"])
        self.assertEqual(self.app.page, "setup")
        self.endpoint.assert_called_once()
        self.child.stop.assert_called_once_with()

    def test_loopback_mode_never_offers_relay(self):
        self.app.options.loopback = True
        self.app.do_activate()
        self.assertFalse(self.choices)
        self.app.start(relay=True)
        self.endpoint.assert_not_called()
        self.addresses.assert_called_once_with(True)

    def test_copy_paste_and_late_clipboard_callback(self):
        self.start()
        self.assertNotIn("Show QR", self.buttons)
        self.clipboard.request_text.assert_not_called()
        self.click("Copy invite")
        self.clipboard.set_text.assert_called_once_with(READY["invite"], -1)
        self.click("Copy")
        self.clipboard.set_text.assert_called_with(OWN, -1)
        self.click("Paste")
        pasted = self.clipboard.request_text.call_args.args[0]
        pasted(self.clipboard, "  mm1.friend\n", None)
        entry = self.app.entry
        self.assertEqual(entry.text, "mm1.friend")
        self.child.send.assert_not_called()
        self.click("Connect")
        self.child.send.assert_called_once_with(dict(type="connect", invite="mm1.friend"))
        self.receive(dict(type="connecting", peer=FRIEND))
        self.assertEqual(self.app.page, "connecting")
        self.assertIn(self.chat.grouped_id(FRIEND), self.labels)
        pasted(self.clipboard, "stale")
        self.assertEqual(entry.text, "mm1.friend")
        self.app.top_action()
        self.child.send.assert_called_with(dict(type="disconnect"))
        self.receive(dict(type="disconnected", reason="cancelled"))
        self.assertEqual(self.app.page, "ready")
        self.app.top_action()
        self.child.stop.assert_called_once_with()

    def test_optional_qr_is_generated_only_on_tap_and_can_be_hidden(self):
        self.encoder_available.return_value = True
        picture = self.gtk.Image.return_value
        picture.get_visible.return_value = False
        with patch.object(self.chat, "qr_png", return_value=b"png") as encode:
            self.start()
            encode.assert_not_called()
            toggle = self.buttons["Show QR"]
            toggle.clicked()
            toggle.set_label.assert_called_once_with("Hide QR")
            encode.assert_called_once_with(READY["invite"])
            self.loader.write.assert_called_once_with(b"png")
            picture.show.assert_called_once_with()
            picture.get_visible.return_value = True
            toggle.clicked()
            toggle.set_label.assert_called_with("Show QR")
            picture.clear.assert_called_once_with()
            picture.hide.assert_called_once_with()
            self.assertEqual(encode.call_count, 1)

    def test_bad_and_stale_paste_do_not_submit_an_old_invite(self):
        self.start()
        self.app.entry.set_text("old")
        self.click("Paste")
        self.clipboard.request_text.call_args.args[0](self.clipboard, "bad value")
        self.assertEqual(self.app.entry.text, "")
        self.click("Paste")
        self.app.entry.set_text("new")
        self.clipboard.request_text.call_args.args[0](self.clipboard, "stale")
        self.assertEqual(self.app.entry.text, "new")
        self.child.send.assert_not_called()

    def test_new_request_after_timeout_replaces_both_id_and_button(self):
        self.start()
        self.receive(dict(type="incoming", peer=FRIEND))
        previous = self.buttons["Accept"]
        other = "10" * 32
        self.receive(dict(type="disconnected", reason="timeout"), dict(type="incoming", peer=other))
        self.assertIn(self.chat.grouped_id(other), self.labels)
        previous.clicked()
        self.child.send.assert_not_called()
        self.click("Accept")
        self.child.send.assert_called_once_with(dict(type="accept", peer=other))

    def test_receiving_mid_scroll_preserves_position(self):
        self.start()
        self.receive(dict(type="incoming", peer=FRIEND))
        self.click("Accept")
        self.receive(dict(type="connected", peer=FRIEND))
        incoming = dict(type="message", peer=FRIEND, text="reply")
        self.receive(dict(incoming, tag=1), dict(incoming, tag=2))
        self.idle_add.assert_called_once_with(self.app.scroll_down, self.app.stream)
        self.adjustment.get_value.return_value = 0
        self.receive(dict(incoming, tag=3))
        self.assertEqual(self.idle_add.call_count, 1)
        self.assertEqual(len(self.app.bubbles), 3)

    def test_open_touch_keyboard_on_release_and_place_caret_in_existing_draft(self):
        view, window, caret = MagicMock(), MagicMock(), MagicMock()
        window.get_width.return_value, window.get_height.return_value = 180, 44
        view.has_focus.return_value = False
        view.window_to_buffer_coords.return_value = (81, 22)
        view.get_iter_at_location.return_value = (True, caret)
        kind = self.ui.Gdk.EventType
        event = SimpleNamespace(button=1, type=kind.BUTTON_PRESS, x=73.2, y=18.9, window=window)
        self.assertTrue(self.ui.focus_composer(view, event))
        view.grab_focus.assert_not_called()
        event.type = kind.BUTTON_RELEASE
        self.assertTrue(self.ui.focus_composer(view, event))
        view.window_to_buffer_coords.assert_called_once_with(view.get_window_type(window), 73, 18)
        view.get_iter_at_location.assert_called_once_with(81, 22)
        view.get_buffer().place_cursor.assert_called_once_with(caret)
        view.grab_focus.assert_called_once()
        view.reset_mock()
        event.y = 44
        self.assertTrue(self.ui.focus_composer(view, event))
        event.y, event.button = 20, 3
        self.assertFalse(self.ui.focus_composer(view, event))
        view.has_focus.return_value, event.button = True, 1
        self.assertFalse(self.ui.focus_composer(view, event))
        view.grab_focus.assert_not_called()

    def test_decline_accept_and_receipts(self):
        output = io.StringIO()
        with redirect_stdout(output), redirect_stderr(output):
            self.start()
            request = dict(type="incoming", peer=FRIEND)
            self.receive(request)
            self.child.send.assert_not_called()
            self.assertIn(self.chat.grouped_id(FRIEND), self.labels)
            self.click("Decline")
            self.child.send.assert_called_once_with(dict(type="decline", peer=FRIEND))
            self.receive(dict(type="disconnected", reason="declined"), request)
            self.click("Accept")
            self.child.send.assert_called_with(dict(type="accept", peer=FRIEND))
            self.assertIsNone(self.app.editor)
            self.receive(dict(type="connected", peer=FRIEND))
            self.app.send_button.set_focus_on_click.assert_called_with(False)
            buf = self.app.editor.get_buffer()
            buf.get_char_count.return_value = 1025
            buf.get_text.return_value = "🙂" * 1025
            self.app.draft_changed(buf)
            self.app.send_button.set_sensitive.assert_called_with(False)
            buf.get_char_count.return_value = 4
            buf.get_text.return_value = "👋\r\n!"
            self.app.draft_changed(buf)
            self.app.send_button.set_sensitive.assert_called_with(True)
            self.click("Send")
            self.child.send.assert_called_with(dict(type="send", text="👋\n!", tag=1))
            receipt = self.app.bubbles[self.app.chat.messages[0]][1]
            self.assertEqual(receipt.text, "Sending…")
            reply = "<b>literal</b>"
            self.receive(dict(type="message", peer=FRIEND, tag=1, text=reply))
            self.assertIn(reply, self.labels)
            self.assertEqual(receipt.text, "Sending…")
            self.receive(dict(type="delivered", tag=1))
            self.assertEqual(receipt.text, "Delivered")
            self.app.top_action()
            self.assertFalse(self.app.bubbles)
            self.assertFalse(self.app.chat.messages)
            self.receive(dict(type="disconnected", reason="ended"))
            self.app.quit()
            self.child.stop.assert_called_once_with()
        self.assertEqual(output.getvalue(), "")

    def test_unexpected_connection_stops_endpoint(self):
        self.start()
        self.receive(dict(type="connected", peer=FRIEND))
        self.assertIsNone(self.app.chat)
        self.assertEqual(self.app.page, "setup")
        self.child.stop.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
