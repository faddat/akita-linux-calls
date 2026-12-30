# SPDX-License-Identifier: GPL-2.0-only
"""Voice v1 protocol fixtures. No networking, GUI or audio devices."""

import base64
from collections import deque
from pathlib import Path
import queue
import subprocess
import sys
import unittest
from unittest.mock import Mock, patch


sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1])]
import chat  # noqa: E402
import synthetic_app  # noqa: E402
import voice_lab as lab  # noqa: E402


SESSION = "0123456789abcdef"
OTHER = "fedcba9876543210"
PEER = "ab" * 32
IP = "10.77.0.1"


def event(state, call=7, *, muted=False, session=SESSION, peer=PEER):
    return dict(type="voice", session=session, peer=peer, state=state, call=call, muted=muted)


def frame(seq=0, call=7, session=SESSION):
    data = base64.b64encode(synthetic_app.LINUX).decode("ascii")
    return dict(type="voice_frame", session=session, call=call, data=data, seq=seq)


class PipeTests(unittest.TestCase):
    def test_synthetic_fixture_uses_exact_pcm_and_fixed_markers(self):
        messages = []
        fake = synthetic_app.Synthetic(messages.append)
        fake.start()
        self.assertEqual(fake.capture(), synthetic_app.pattern(83))
        fake.receive(synthetic_app.pattern(97))
        fake.mute(True)
        self.assertIsNone(fake.capture())
        fake.mute(False)
        with self.assertRaises(ValueError):
            fake.receive(bytes(640))
        fake.stop()
        self.assertEqual(messages, ["START", "TX", "RX APPLE", "MUTE", "UNMUTE", "RX INVALID", "STOP"])
        self.assertEqual(synthetic_app.PEERS[synthetic_app.pattern(73)], "ANDROID")

    def test_capability_probe(self):
        with patch.object(subprocess, "run") as run:
            run.return_value.stdout = b"1\n"
            self.assertTrue(lab.supported("/test/helper"))
            self.assertEqual(run.call_args.args[0], ["/test/helper", "--voice-version"])
            for bad in (b"", b"2\n", b"1\n1", b"1"):
                run.return_value.stdout = bad
                self.assertFalse(lab.supported("/test/helper"))
            run.side_effect = subprocess.TimeoutExpired("helper", 3)
            self.assertFalse(lab.supported("/test/helper"))

    def test_local_start_preserves_voice_and_rejects_relay_with_local_flag(self):
        with patch.object(chat, "identity_dir", return_value="/test/dir"), \
                patch.object(chat.subprocess, "Popen") as spawn, patch.object(chat.threading, "Thread"):
            with self.assertRaises(ValueError):
                chat.Endpoint("/helper", relay=True, voice=True)
            spawn.assert_not_called()
            endpoint = chat.Endpoint("/helper", IP, voice=True)
            self.assertEqual(endpoint.outbox.get_nowait(),
                             dict(type="start", dir="/test/dir", bind=IP, port=0, voice=True))
            endpoint.inbox.put(frame())
            endpoint.send(frame())
            endpoint.discard_audio()
            self.assertEqual(list(endpoint.events()), [])
            with self.assertRaises(queue.Empty):
                endpoint.outbox.get_nowait()
            endpoint.inbox.put(frame())
            endpoint.failed.set()
            self.assertEqual(list(endpoint.events()), [{"type": "stopped"}])
            endpoint.stop()

    def test_relay_start_omits_both_voice_fields_without_separate_opt_in(self):
        with patch.object(chat, "identity_dir", return_value="/test/private") as directory, \
                patch.object(chat.subprocess, "Popen") as spawn, patch.object(chat.threading, "Thread"):
            for options in (dict(address=IP, relay_voice=True), dict(relay_voice=True),
                            dict(relay=True, address=IP, relay_voice=True),
                            dict(relay=True, voice=True, relay_voice=True),
                            dict(relay=True, relay_voice=1), dict(relay=True, relay_voice="true")):
                with self.subTest(options=options), self.assertRaises(ValueError):
                    chat.Endpoint("/helper", **options)
            directory.assert_not_called()
            spawn.assert_not_called()
            plain = chat.Endpoint("/helper", relay=True)
            directory.assert_called_once_with(relay=True)
            self.assertFalse(plain.voice_enabled)
            self.assertEqual(plain.outbox.get_nowait(), dict(type="start", dir="/test/private", profile="relay"))
            plain.stop()

    def test_bounded_audio_prioritizes_control_and_drops_late_pcm(self):
        box = lab.Mailbox(1)
        with patch.object(lab.time, "monotonic_ns", return_value=1_000_000_000) as clock:
            for i in range(100):
                box.put_nowait(frame(i))
            box.put_nowait(event("ended"))
            with self.assertRaises(queue.Full):
                box.put_nowait(event("ready", 0))
            self.assertEqual(box.get_nowait()["state"], "ended")
            self.assertEqual(box.get_nowait()["seq"], 97)
            clock.return_value = 1_100_000_000
            with self.assertRaises(queue.Empty):
                box.get_nowait()


class CallTests(unittest.TestCase):
    def setUp(self):
        self.endpoint = Mock()
        self.factory = Mock()
        self.audio = self.factory.return_value
        self.clock = self.enterContext(patch.object(lab.time, "monotonic_ns", return_value=1_000_000_000))
        self.audio.capture_ns = self.clock.return_value
        self.audio.capture.return_value = synthetic_app.LINUX
        self.retired = deque(maxlen=16)
        self.voice = lab.Voice(self.endpoint, PEER, self.factory, self.retired)
        self.voice.focus(True)

    def ready(self):
        self.voice.event(event("ready", 0))
        self.assertEqual(self.voice.state, "ready")

    def active(self):
        self.ready()
        self.voice.place()
        self.endpoint.send.assert_called_once_with(dict(type="voice_call", session=SESSION))
        self.voice.event(event("dialing"))
        self.voice.event(frame())
        self.factory.assert_not_called()
        self.voice.event(event("active"))
        self.audio.start.assert_called_once_with()
        self.assertEqual(self.voice.state, "active")

    def test_no_implicit_audio_and_explicit_answer(self):
        self.voice.place()
        self.endpoint.send.assert_not_called()
        self.ready()
        self.voice.event(event("ringing"))
        self.voice.event(frame())
        self.factory.assert_not_called()
        self.voice.answer()
        self.endpoint.send.assert_called_once_with(dict(type="voice_accept", session=SESSION, call=7))
        self.factory.assert_not_called()
        self.voice.event(event("active"))
        self.voice.event(event("active"))
        self.audio.start.assert_called_once_with()

    def test_unexpected_active_cannot_answer_a_ring(self):
        self.ready()
        self.voice.event(event("ringing"))
        self.voice.event(event("active"))
        self.factory.assert_not_called()
        self.endpoint.send.assert_called_once_with(dict(type="voice_end", session=SESSION, call=7))

    def test_decline_timeout_and_ended_need_new_consent(self):
        self.ready()
        self.voice.event(event("ringing"))
        self.voice.end()
        self.endpoint.send.assert_called_once_with(dict(type="voice_end", session=SESSION, call=7))
        self.voice.event(event("ended"))
        self.voice.place()
        self.assertEqual(self.voice.state, "ended")
        self.ready()
        self.voice.event(event("ringing", 9))
        self.voice.deadline = 0
        self.voice.tick()
        self.endpoint.send.assert_called_with(dict(type="voice_end", session=SESSION, call=9))
        self.factory.assert_not_called()

    def test_incoming_wins_race_and_crossed_calls_end(self):
        self.ready()
        self.voice.place()
        self.voice.event(event("ringing"))
        self.assertEqual(self.voice.state, "ringing")
        self.assertEqual(self.endpoint.send.call_count, 1)
        self.voice.event(event("ended"))
        self.ready()
        self.voice.place()
        self.voice.event(event("dialing", 8))
        self.voice.event(event("ended", 8))
        self.ready()
        self.factory.assert_not_called()

    def test_background_during_dial_pending_id_and_during_ring(self):
        self.ready()
        self.voice.place()
        self.voice.focus(False)
        self.voice.focus(True)
        self.voice.event(event("dialing"))
        self.endpoint.send.assert_called_with(dict(type="voice_end", session=SESSION, call=7))
        self.voice.event(event("active"))
        self.voice.event(event("ended"))
        self.ready()
        self.voice.focus(False)
        self.voice.event(event("ringing", 9))
        self.endpoint.send.assert_called_with(dict(type="voice_end", session=SESSION, call=9))
        self.voice.focus(True)
        self.voice.answer()
        self.factory.assert_not_called()

    def test_background_and_late_events_cannot_restart_audio(self):
        self.active()
        self.voice.focus(False)
        self.audio.stop.assert_called_once_with()
        self.endpoint.send.assert_called_with(dict(type="voice_end", session=SESSION, call=7))
        self.voice.focus(True)
        self.voice.event(event("active"))
        self.voice.event(frame())
        self.voice.tick()
        self.audio.capture.assert_not_called()
        self.audio.receive.assert_not_called()
        self.voice.event(event("ended"))
        self.ready()
        self.voice.event(event("ringing"))
        self.assertEqual(self.voice.state, "ready")
        self.factory.assert_called_once_with()

    def test_no_pcm_on_wrong_peer_session_call_duplicate_or_malformed_frame(self):
        self.active()
        for invalid in (event("ended", 8), event("unavailable", 0, session=OTHER),
                        event("ended", peer="fa" * 32), frame(call=8), frame(session=OTHER),
                        frame(-1), frame(True), dict(frame(), data="!"), dict(frame(), data="*" * 856),
                        dict(frame(), data="2" * 856)):
            self.voice.event(invalid)
        self.audio.receive.assert_not_called()
        self.voice.event(frame(8))
        self.voice.event(frame(8))
        self.voice.event(frame(7))
        self.audio.receive.assert_called_once_with(synthetic_app.LINUX)
        self.voice.tick()
        expected = frame()
        del expected["seq"]
        expected["expires_ns"] = self.audio.capture_ns + 80_000_000
        self.endpoint.send.assert_called_with(expected)
        self.assertEqual(len(expected["data"]), 856)

    def test_send_deadline_uses_original_capture_time_and_skips_stale_mic_data(self):
        self.active()
        self.endpoint.send.reset_mock()
        self.clock.return_value = self.audio.capture_ns + 79_000_000
        self.voice.tick()
        command = self.endpoint.send.call_args.args[0]
        self.assertEqual(command["expires_ns"], self.audio.capture_ns + 80_000_000)
        self.clock.return_value += 1_000_000
        self.voice.tick()
        self.endpoint.send.assert_called_once()

    def test_stale_or_malformed_frame_expiry_does_not_affect_sequence_or_playback(self):
        self.active()
        now = self.clock.return_value
        for expires in (None, True, 0, -1, now - 1, now, "2000000000", 2e9, 1 << 64):
            self.voice.event(dict(frame(10), expires_ns=expires))
        self.audio.receive.assert_not_called()
        self.voice.event(dict(frame(9), expires_ns=now + 1))
        self.audio.receive.assert_called_once_with(synthetic_app.LINUX)
        self.voice.event(frame(10))  # Older helpers have no deadline.
        self.assertEqual(self.audio.receive.call_count, 2)

    def test_mute_is_local_first_and_unmute_waits_for_ack(self):
        self.active()
        self.voice.toggle_mute()
        self.assertTrue(self.voice.muted)
        self.audio.mute.assert_called_with(True)
        self.endpoint.outbox.discard_audio.assert_called_once_with()
        self.endpoint.send.assert_called_with(dict(type="voice_mute", session=SESSION, call=7, muted=True))
        self.voice.event(event("active", muted=False))
        self.voice.tick()
        self.voice.event(event("active", muted=True))
        self.voice.toggle_mute()
        self.endpoint.send.assert_called_with(dict(type="voice_mute", session=SESSION, call=7, muted=False))
        self.voice.event(event("active", muted=True))
        self.voice.tick()
        self.assertTrue(self.voice.muted)
        self.assertEqual(self.endpoint.send.call_count, 3)
        self.voice.event(event("active", muted=False))
        self.voice.tick()
        self.assertFalse(self.voice.muted)
        self.audio.mute.assert_called_with(False)
        self.assertEqual(self.endpoint.send.call_args.args[0]["type"], "voice_frame")

    def test_local_stop_precedes_failed_end_command(self):
        self.active()

        def failure(command):
            self.audio.stop.assert_called_once_with()
            self.assertIsNone(self.voice.audio)
            raise OSError

        self.endpoint.send.side_effect = failure
        with self.assertRaises(OSError):
            self.voice.end()

    def test_missing_mute_ack_is_fatal(self):
        self.active()
        self.voice.toggle_mute()
        self.voice.deadline = 0
        with self.assertRaises(OSError):
            self.voice.tick()
        self.audio.stop.assert_called_once_with()

    def test_denied_device_declines_and_audio_failure_ends_without_retry(self):
        self.ready()
        self.factory.check_permission.side_effect = PermissionError
        self.voice.place()
        self.endpoint.send.assert_not_called()
        self.voice.event(event("ringing"))
        self.voice.answer()
        self.endpoint.send.assert_called_once_with(dict(type="voice_end", session=SESSION, call=7))
        self.factory.assert_not_called()
        self.voice.event(event("ended"))
        self.ready()
        self.factory.check_permission.side_effect = None
        self.voice.place()
        self.voice.event(event("dialing", 9))
        self.audio.start.side_effect = OSError("sensitive")
        self.voice.event(event("active", 9))
        self.audio.stop.assert_called_once_with()
        self.endpoint.send.assert_called_with(dict(type="voice_end", session=SESSION, call=9))
        self.assertNotIn("sensitive", self.voice.problem)
        self.voice.event(event("ended", 9))
        self.ready()
        self.factory.assert_called_once_with()

    def test_bad_capture_and_remote_unavailable_release_streams(self):
        self.active()
        self.audio.capture.return_value = bytes(638)
        self.voice.tick()
        self.audio.stop.assert_called_once_with()
        self.assertEqual(self.voice.state, "ending")
        self.voice.event(event("unavailable", 0))
        self.assertEqual(self.voice.state, "unavailable")
        self.voice.place()
        self.assertEqual(self.endpoint.send.call_count, 2)

    def test_reconnected_chat_ignores_old_session(self):
        self.active()
        self.voice.close()
        self.audio.stop.assert_called_once_with()
        next_call = lab.Voice(self.endpoint, PEER, self.factory, self.retired)
        next_call.focus(True)
        next_call.event(event("ready", 0))
        next_call.event(event("ringing"))
        self.assertEqual(next_call.state, "waiting")
        next_call.event(event("ready", 0, session=OTHER))
        next_call.event(event("active"))
        self.assertEqual(next_call.state, "ready")
        self.factory.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
