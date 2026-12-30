# SPDX-License-Identifier: GPL-2.0-only
"""Exercise Iroh Check with the real Session and inert UI, pipe and audio fixtures."""

from contextlib import redirect_stdout
import importlib.util
import io
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch
import xml.etree.ElementTree as ET

IROH = Path(__file__).resolve().parents[1]
TOUCH = IROH / "touch"
sys.path.insert(0, str(IROH / "client"))


class Application:
    def __init__(self, application_id):
        self.application_id = application_id

    def quit(self):
        self.do_shutdown()

    def do_shutdown(self):
        pass


def widget(*, label="", **_kwargs):
    item = Mock(text=label)
    item.get_text.side_effect = lambda: item.text
    item.set_text.side_effect = item.set_label.side_effect = lambda text: setattr(item, "text", text)
    item.set_visible.side_effect = lambda value: setattr(item, "visible", value)
    item.show.side_effect = lambda: item.set_visible(True)
    item.hide.side_effect = lambda: item.set_visible(False)
    item.set_fraction.side_effect = lambda value: setattr(item, "fraction", value)
    item.connect.side_effect = lambda event, action: setattr(item, event, lambda: action(item))
    return item


def load_ui():
    spec = importlib.util.spec_from_file_location("touch_app_fixture", TOUCH / "app.py")
    module = importlib.util.module_from_spec(spec)
    gtk = Mock(Application=Application)
    gtk.Label.side_effect = gtk.Button.side_effect = gtk.ProgressBar.side_effect = widget
    glib = Mock(IO_IN=1, IO_ERR=2, IO_HUP=4, PRIORITY_DEFAULT=0)
    glib.io_add_watch.return_value = 1
    repo = SimpleNamespace(Gdk=Mock(), Gtk=gtk, GLib=glib)
    with patch.dict(sys.modules, {"gi": Mock(), "gi.repository": repo}):
        spec.loader.exec_module(module)
    return module


class TouchTests(unittest.TestCase):
    def setUp(self):
        self.ui = load_ui()
        self.child = Mock(fd=42)
        self.ui.Transport = Mock(return_value=self.child)
        self.stats = dict(tx_frames=0, rx_frames=0, tx_level=0.0, rx_level=0.0, fresh=False)
        self.factory = Mock()
        self.audio = self.factory.return_value
        self.audio.stats.side_effect = self.stats.copy
        self.now = 0.0
        self.command = ["/paired/helper", "run", "--key", "/private/identity"]
        self.check = self.ui.Check(self.command, self.factory, "phone", clock=lambda: self.now)
        capture = redirect_stdout(io.StringIO())
        self.output = capture.__enter__()
        self.addCleanup(capture.__exit__, None, None, None)
        self.check.do_activate()

    def event(self, kind, **fields):
        self.child.read.return_value = [{"type": kind, **fields}]
        self.assertTrue(self.check.read(None, None))

    def outgoing(self):
        self.event("ready")
        self.check.dial.clicked()
        self.event("connected", incoming=False)
        self.event("control", data="answer")

    def test_launcher_and_synthetic_scope(self):
        ui = self.check
        self.assertEqual(ui.application_id, "org.akita.IrohCheck")
        ui.window.set_default_size.assert_called_with(360, 700)
        self.ui.Transport.assert_called_once_with(self.command)
        ui.do_activate()
        self.ui.Transport.assert_called_once()
        labels = [item.kwargs["label"] for item in self.ui.Gtk.Label.call_args_list]
        for text in ("Iroh Check", "Mac", "USB", "Synthetic speech", "No microphone or playback", "No emergency calls"):
            self.assertIn(text, labels)
        self.event("ready")
        self.child.send.assert_not_called()
        self.factory.assert_not_called()
        self.assertEqual(ui.dial.text, "Call Mac")
        self.assertEqual(ui.link_time.text, "—")
        self.assertFalse(ui.mute.visible)
        self.assertNotIn("/private", self.output.getvalue())

    def test_outgoing_call_meters_mute_and_final_readings(self):
        ui = self.check
        self.event("ready")
        ui.dial.clicked()
        self.event("connected", incoming=False)
        self.event("audio", data="YWJj")
        self.factory.assert_not_called()
        self.assertEqual(self.child.send.call_args_list, [call("connect", None), call("control", "call")])
        self.event("control", data="answer")
        self.audio.start.assert_called_once()
        self.assertTrue(ui.mute.visible)
        self.stats.update(tx_frames=100, rx_frames=98, tx_level=0.1, rx_level=0.01, fresh=True)
        self.now = 2
        ui.tick()
        self.assertEqual(ui.timer.text, "00:02")
        self.assertEqual(ui.tx.count.text, "100 frames")
        self.assertEqual(ui.rx.count.text, "98 frames")
        self.assertGreater(ui.tx.bar.fraction, ui.rx.bar.fraction)
        self.assertGreater(ui.rx.bar.fraction, 0)
        self.child.send.assert_called_with("control", "ping")
        self.now += 0.008
        self.event("control", data="pong")
        ui.tick()
        self.assertEqual(ui.link_time.text, "8 ms")
        ui.mute.clicked()
        self.audio.mute.assert_called_with(True)
        self.assertEqual(ui.status.text, "Sending silence")
        self.assertEqual(ui.tx.bar.fraction, 0)
        self.assertGreater(ui.rx.bar.fraction, 0)
        ui.mute.clicked()
        self.audio.mute.assert_called_with(False)
        self.assertIn("AKITA_MUTE phone 1\nAKITA_MUTE phone 0", self.output.getvalue())
        self.stats.update(tx_frames=101, fresh=False)
        ui.tick()
        self.assertEqual(ui.rx.bar.fraction, 0)
        self.assertEqual(ui.rx.caption.text, "Waiting for data")
        self.stats["rx_frames"] = 99
        ui.end.clicked()
        self.audio.stop.assert_called_once()
        self.event("disconnected")
        self.assertEqual(ui.rx.count.text, "99 frames")
        self.assertEqual(ui.tx.bar.fraction, 0)
        self.assertEqual(ui.link_title.text, "Last round trip")
        self.assertIsNone(ui.audio)
        self.now = 50
        ui.tick()
        self.assertEqual(ui.timer.text, "00:02")
        ui.dial.clicked()
        self.assertFalse(ui.timer.visible)
        self.assertEqual(ui.link_time.text, "—")
        self.assertEqual(ui.tx.count.text, "0 frames")
        self.assertEqual(ui.rx.count.text, "0 frames")

    def test_incoming_decline_then_explicit_answer(self):
        ui = self.check
        self.event("ready")
        for decline in (True, False):
            self.event("connected", incoming=True)
            self.assertFalse(ui.answer.visible)
            self.event("control", data="call")
            self.assertTrue(ui.answer.visible)
            self.assertEqual(ui.end.text, "Decline")
            self.event("control", data="answer")
            self.factory.assert_not_called()
            if decline:
                ui.end.clicked()
                self.child.send.assert_has_calls([call("control", "decline"), call("disconnect", None)])
                self.event("disconnected")
            else:
                ui.answer.clicked()
                self.child.send.assert_called_with("control", "answer")
                self.audio.start.assert_called_once()
                self.event("control", data="hangup")
                self.audio.stop.assert_called_once()

    def test_helper_failure_and_retry_do_not_redial(self):
        self.outgoing()
        self.child.read.side_effect = EOFError()
        self.assertFalse(self.check.read(None, None))
        self.audio.stop.assert_called_once()
        self.assertEqual(self.check.dial.text, "Retry Iroh")
        self.check.tick()
        self.child.close.assert_called_once()
        self.child.send.reset_mock()
        self.check.dial.clicked()
        self.assertEqual(self.ui.Transport.call_count, 2)
        self.child.send.assert_not_called()

    def test_close_during_call(self):
        self.outgoing()
        self.check.quit()
        self.audio.stop.assert_called_once()
        self.child.send.assert_has_calls([call("control", "hangup"), call("disconnect", None)])
        self.child.close.assert_called_once()
        self.ui.GLib.source_remove.assert_called_once_with(1)

    def test_counterscale_and_rtt_never_invent_data(self):
        for value in (float("nan"), float("inf"), -1, 0, 0.001):
            self.assertEqual(self.ui.meter_fraction(value), 0)
        self.assertEqual(self.ui.meter_fraction(1.2), 1)
        timer = self.ui.RoundTrip()
        timer.pong(0)
        self.assertEqual(timer.display(0, False), "—")
        timer.ping(1)
        timer.ping(3)
        self.assertEqual(timer.display(3, True), "Waiting for reply")
        timer.pong(3.01)
        timer.pong(3.02)
        self.assertEqual(timer.display(3.02, False), "—")
        timer.ping(5)
        timer.pong(5.0004)
        self.assertEqual(timer.display(5.1, True), "<1 ms")
        self.assertEqual(timer.display(10, True), "Measuring…")

    def test_launcher_icon_embeds_no_external_asset(self):
        icon = ET.parse(TOUCH / "iroh-check.svg").getroot()
        self.assertEqual(icon.get("viewBox"), "0 0 128 128")
        self.assertFalse(any("href" in key for element in icon.iter() for key in element.attrib))


if __name__ == "__main__":
    unittest.main()
