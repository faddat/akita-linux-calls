"""Offline tests for registration and mute UI state without GTK or VoIP."""

from __future__ import annotations

import importlib.util
import pathlib
import sys
import types
import unittest
from unittest import mock

DIALER_DIR = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(DIALER_DIR))


class FakeGLib:
    @staticmethod
    def idle_add(callback, *args):
        return callback(*args)

    @staticmethod
    def timeout_add_seconds(_seconds, _callback, *_args):
        return 1


class FakeGtkApplication:
    pass


def load_app_without_gtk():
    gi = types.ModuleType("gi")
    gi.require_version = lambda *_args: None
    repository = types.ModuleType("gi.repository")
    repository.GLib = FakeGLib
    repository.Gtk = types.SimpleNamespace(Application=FakeGtkApplication)
    repository.Gdk = types.SimpleNamespace()
    repository.Pango = types.SimpleNamespace()
    gi.repository = repository

    name = "_akita_dialer_ui_state_test_app"
    spec = importlib.util.spec_from_file_location(name, DIALER_DIR / "app.py")
    module = importlib.util.module_from_spec(spec)
    with mock.patch.dict(sys.modules, {"gi": gi, "gi.repository": repository, name: module}):
        spec.loader.exec_module(module)
    return module


UI = load_app_without_gtk()


class FakeStyle:
    def __init__(self):
        self.classes: set[str] = set()

    def add_class(self, name):
        self.classes.add(name)

    def remove_class(self, name):
        self.classes.discard(name)


class FakeWidget:
    def __init__(self, text=""):
        self.text = text
        self.sensitive = True
        self.visible = True
        self.style = FakeStyle()

    def get_text(self):
        return self.text

    def set_text(self, text):
        self.text = text

    def set_label(self, text):
        self.text = text

    def set_sensitive(self, value):
        self.sensitive = value

    def set_visible(self, value):
        self.visible = value

    def get_style_context(self):
        return self.style


class FakeBackend:
    def __init__(self):
        self.running = True
        self.start_kwargs = None
        self.start_error = None
        self.commands: list[str] = []
        self.dials: list[str] = []
        self.closed = 0
        self.command_error = None

    def start(self, **kwargs):
        self.start_kwargs = kwargs
        if self.start_error is not None:
            raise self.start_error
        self.running = True

    def close(self):
        self.closed += 1
        self.running = False

    def command(self, value):
        if self.command_error is not None:
            raise self.command_error
        self.commands.append(value)

    def dial(self, uri):
        self.dials.append(uri)

    def answer(self):
        pass

    def hangup(self):
        pass


def make_dialer(*, authenticated=True):
    dialer = object.__new__(UI.Dialer)
    dialer.lab_tls = False
    dialer.lab_peer = None
    dialer.lab_extension = None
    dialer.low_data = False
    dialer.backend = FakeBackend()
    dialer.endpoint = {
        "enabled": True,
        "host": "192.168.1.40",
        "port": "5060",
        "bind": "192.168.1.25",
        "account": "alice",
        "auth_user": "alice-login" if authenticated else "",
        "auth_pass": "not-for-display" if authenticated else "",
    }
    dialer.state = "starting"
    dialer.registration = None
    dialer.mute_pending = False
    dialer.mute_revision = 0
    dialer.last_health = False
    dialer.setup_dialog = None
    dialer.call_started_at = None
    dialer.timer_label = FakeWidget()
    dialer.status_label = FakeWidget("Starting…")
    dialer.peer_label = FakeWidget()
    dialer.endpoint_badge = FakeWidget("SIP")
    dialer.scope_label = FakeWidget()
    dialer.entry = FakeWidget("1002")
    dialer.call_button = FakeWidget("Call extension")
    dialer.answer_button = FakeWidget("Answer")
    dialer.end_button = FakeWidget("End call")
    dialer.setup_button = FakeWidget("Endpoint")
    dialer.mute_button = FakeWidget("Mute")
    return dialer


class TestDirectTLS(unittest.TestCase):
    CONNECTED = "1001@10.77.0.1: Call established: sip:1002@10.77.0.2:5061;transport=tls"
    AUDIO = "dtls_srtp: ---> DTLS-SRTP complete (audio/RTP) Profile=example"
    VERIFIED = "dtls_srtp: verified SHA-256 fingerprint OK"

    def setUp(self):
        self.printed = mock.patch("builtins.print")
        self.printed.start()
        self.addCleanup(self.printed.stop)
        d = self.d = make_dialer(authenticated=False)
        d.lab_peer = 1
        d.lab_extension = "1002"
        d.endpoint.update(host="10.77.0.2", port="5061", bind="10.77.0.1", account="1001")
        d.lab_tls = True
        d.tls_events = set()
        d.tls_pending = False
        d.tls_revision = 0
        d.backend.running = True
        d.state = "idle"
        d.on_dial(None)

    def test_fixed_transport_and_media_gate(self):
        self.assertEqual(self.d.backend.dials, ["sip:1002@10.77.0.2:5061;transport=tls"])
        self.d.backend_line(self.CONNECTED)
        self.assertNotEqual(self.d.state, "active")
        self.d.backend_line(self.VERIFIED)
        self.d.backend_line(self.AUDIO.replace("/RTP", "/RTCP"))
        self.assertNotEqual(self.d.state, "active")
        self.d.backend_line(self.AUDIO)
        self.assertEqual(self.d.state, "active")
        self.d.media_timeout(self.d.tls_revision)
        self.assertEqual(self.d.state, "active")

    def test_reverse_event_order_and_next_call(self):
        for line in (self.AUDIO, self.VERIFIED, self.CONNECTED):
            self.d.backend_line(line)
        self.assertEqual(self.d.state, "active")
        self.d.backend_line("call: terminated")
        self.d.on_dial(None)
        self.d.backend_line(self.CONNECTED)
        self.assertEqual(self.d.state, "answering")
        self.assertEqual(self.d.tls_events, set())

    def test_timeout_and_late_completion(self):
        self.d.backend_line(self.CONNECTED)
        prior = self.d.tls_revision
        self.d.media_timeout(prior)
        self.assertEqual(self.d.state, "ending")
        self.d.backend_line(self.AUDIO)
        self.d.backend_line(self.VERIFIED)
        self.d.backend_line(self.CONNECTED)
        self.assertEqual(self.d.state, "ending")
        self.d.backend_line("call: ended")
        self.d.on_dial(None)
        self.d.backend_line(self.CONNECTED)
        self.d.media_timeout(prior)
        self.assertEqual(self.d.state, "answering")

    def test_unsigned_status_is_not_confirmation(self):
        self.d.backend_line(self.CONNECTED)
        for line in ("dtls_srtp: could not verify remote fingerprint", "Via: SIP/2.0/UDP 10.77.0.1", self.AUDIO):
            self.d.backend_line(line)
        self.assertNotEqual(self.d.state, "active")


class RegistrationUiTests(unittest.TestCase):
    def setUp(self):
        self.dialer = make_dialer()

    def registered_line(self, account="alice", domain="192.168.1.40"):
        return f"{account}@{domain}: (prio 0) {{0/UDP/v4}} 200 OK (pbx) [1 binding]"

    def failed_line(self):
        return "reg: sip:alice@192.168.1.40 (prio 0): 401 Unauthorized (pbx)"

    def test_authenticated_line_waits_for_matching_registration_before_dial(self):
        dialer = self.dialer
        dialer.start_backend()

        self.assertEqual(dialer.backend.start_kwargs["auth_user"], "alice-login")
        self.assertEqual(dialer.backend.start_kwargs["auth_pass"], "not-for-display")
        self.assertTrue(dialer.last_health)
        self.assertEqual(dialer.state, "idle")
        self.assertEqual(dialer.status_label.text, "Registering…")
        self.assertFalse(dialer.call_button.sensitive)

        dialer.backend_line(self.registered_line(account="mallory"))
        dialer.backend_line(self.registered_line(domain="192.168.1.41"))
        self.assertIsNone(dialer.registration)
        self.assertFalse(dialer.call_button.sensitive)

        dialer.backend_line(self.failed_line())
        self.assertEqual(dialer.registration, "failed")
        self.assertEqual(dialer.state, "error")
        self.assertEqual(dialer.status_label.text, "Registration failed")
        dialer.on_dial(None)
        self.assertEqual(dialer.backend.dials, [])

        dialer.backend_line(self.registered_line())
        self.assertEqual(dialer.registration, "registered")
        self.assertEqual(dialer.state, "idle")
        self.assertEqual(dialer.status_label.text, "SIP registered")
        self.assertTrue(dialer.call_button.sensitive)

        dialer.on_dial(None)
        self.assertEqual(dialer.backend.dials, ["sip:1002@192.168.1.40:5060"])
        self.assertEqual(dialer.state, "calling")
        self.assertNotIn("not-for-display", dialer.status_label.text + dialer.peer_label.text)

    def test_registration_event_before_line_started_is_retained(self):
        dialer = self.dialer
        dialer.backend_line(self.registered_line())
        self.assertEqual(dialer.state, "starting")
        self.assertEqual(dialer.registration, "registered")

        self.assertFalse(dialer.line_started())
        self.assertEqual(dialer.state, "idle")
        self.assertEqual(dialer.status_label.text, "SIP registered")
        self.assertTrue(dialer.call_button.sensitive)

    def test_process_loss_clears_registration_and_surfaces_error_once(self):
        dialer = self.dialer
        dialer.start_backend()
        dialer.backend_line(self.registered_line())
        self.assertEqual(dialer.registration, "registered")

        dialer.backend.running = False
        self.assertTrue(dialer.check_line())
        self.assertEqual(dialer.registration, None)
        self.assertEqual(dialer.state, "error")
        self.assertEqual(dialer.status_label.text, "SIP process stopped")
        self.assertFalse(dialer.last_health)
        dialer.check_line()
        self.assertEqual(dialer.status_label.text, "SIP process stopped")

    def test_initial_start_failure_does_not_claim_registration_or_health(self):
        dialer = self.dialer
        dialer.backend.start_error = RuntimeError("spawn failed")

        dialer.start_backend()

        self.assertEqual(dialer.state, "error")
        self.assertEqual(dialer.status_label.text, "Baresip unavailable")
        self.assertFalse(dialer.last_health)
        self.assertIsNone(dialer.registration)
        self.assertTrue(dialer.check_line())
        self.assertEqual(dialer.status_label.text, "Baresip unavailable")

    def test_failed_reconnect_does_not_replace_start_error_on_health_poll(self):
        dialer = self.dialer
        dialer.last_health = True
        dialer.state = "starting"
        dialer.backend.running = False
        dialer.backend.start_error = RuntimeError("spawn failed")

        dialer.start_backend()
        self.assertEqual(dialer.status_label.text, "Baresip unavailable")
        dialer.check_line()

        self.assertEqual(dialer.status_label.text, "Baresip unavailable")
        self.assertFalse(dialer.last_health)


class MuteUiTests(unittest.TestCase):
    def setUp(self):
        self.dialer = make_dialer(authenticated=False)
        self.dialer.state = "active"
        self.dialer.status_label.set_text("Connected")

    def test_mute_acknowledgements_are_confirmed_and_duplicate_taps_are_ignored(self):
        dialer = self.dialer
        dialer.on_mute(None)
        dialer.on_mute(None)
        self.assertEqual(dialer.backend.commands, ["/mute"])
        self.assertTrue(dialer.mute_pending)
        self.assertFalse(dialer.mute_button.sensitive)
        self.assertEqual(dialer.mute_button.text, "Wait…")

        dialer.backend_line("\x1b[32mcall muted\x1b[0m\r")
        self.assertFalse(dialer.mute_pending)
        self.assertTrue(dialer.mute_button.sensitive)
        self.assertEqual(dialer.mute_button.text, "Unmute")
        self.assertIn("silenced", dialer.mute_button.style.classes)
        self.assertEqual(dialer.status_label.text, "Outgoing audio muted")

        dialer.on_mute(None)
        dialer.backend_line("call un-muted")
        self.assertFalse(dialer.mute_pending)
        self.assertEqual(dialer.mute_button.text, "Mute")
        self.assertNotIn("silenced", dialer.mute_button.style.classes)
        self.assertEqual(dialer.status_label.text, "Connected")

    def test_mute_timeout_does_not_retry_and_late_ack_resolves_unknown(self):
        dialer = self.dialer
        dialer.on_mute(None)
        revision = dialer.mute_revision

        self.assertFalse(dialer.mute_timeout(revision))
        self.assertEqual(dialer.backend.commands, ["/mute"])
        self.assertTrue(dialer.mute_pending)
        self.assertFalse(dialer.mute_button.sensitive)
        self.assertEqual(dialer.mute_button.text, "Unknown")
        self.assertEqual(dialer.status_label.text, "Mute unconfirmed")

        dialer.backend_line("call muted")
        self.assertFalse(dialer.mute_pending)
        self.assertTrue(dialer.mute_button.sensitive)
        self.assertEqual(dialer.mute_button.text, "Unmute")

    def test_old_mute_timeout_cannot_change_a_later_call(self):
        dialer = self.dialer
        dialer.on_mute(None)
        old_revision = dialer.mute_revision

        dialer.set_state("idle", "Call ended", "Ready")
        dialer.set_state("active", "Connected", "Peer 1002")
        self.assertGreater(dialer.mute_revision, old_revision)
        self.assertFalse(dialer.mute_pending)
        self.assertEqual(dialer.mute_button.text, "Mute")

        dialer.mute_timeout(old_revision)
        self.assertEqual(dialer.status_label.text, "Connected")
        self.assertTrue(dialer.mute_button.sensitive)

    def test_mute_write_failure_is_shown_as_unconfirmed_without_retry(self):
        dialer = self.dialer
        dialer.backend.command_error = RuntimeError("Baresip is not running.")

        dialer.on_mute(None)

        self.assertEqual(dialer.backend.commands, [])
        self.assertTrue(dialer.mute_pending)
        self.assertFalse(dialer.mute_button.sensitive)
        self.assertEqual(dialer.mute_button.text, "Unknown")
        self.assertEqual(dialer.status_label.text, "Mute unconfirmed")

    def test_window_close_closes_backend_without_gtk(self):
        self.assertFalse(self.dialer.on_close())
        self.assertEqual(self.dialer.backend.closed, 1)


if __name__ == "__main__":
    unittest.main()
