# SPDX-License-Identifier: GPL-2.0-only
"""Offline checks for the Mac desk fixture. No processes, sockets or live frames."""

import base64
from contextlib import redirect_stderr, redirect_stdout
import io
from pathlib import Path
import struct
import sys
import unittest
from unittest.mock import Mock, call, patch


with patch.object(sys, "path", [str(Path(__file__).resolve().parents[1]), *sys.path]):
    from compact.desk import check_mac as app
    from apple_art import art


class Clock:
    now = 0

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


def pixel(x, y):
    return len(app.HEADER) + ((y * 15 // 4) * 1080 + x * 15 // 4) * 3


def screen(name):
    frame = bytearray(len(app.HEADER) + 1080 * 2400 * 3)
    frame[:len(app.HEADER)] = app.HEADER
    for x, y, color in app.CONTROLS[name]:
        offset = pixel(x, y)
        frame[offset:offset + 3] = bytes.fromhex(color)
    return frame


class DeskScreen(unittest.TestCase):
    def test_send_ignores_the_draft_but_requires_an_enabled_button(self):
        frame = screen("send")
        letter = pixel(26, 480)
        frame[letter:letter + 3] = bytes.fromhex("f2f9ff")
        self.assertTrue(app.matches(frame, "send"))
        for y in (470, 489):
            with self.subTest(y=y):
                button = pixel(237, y)
                frame[button:button + 3] = bytes.fromhex("203044")
                self.assertFalse(app.matches(frame, "send"))
                frame[button:button + 3] = bytes.fromhex("5adead")

    def setUp(self):
        self.clock = self.enterContext(patch.object(app, "time", Clock()))
        self.monitor = Mock()
        self.phone = app.Phone("work", self.monitor, "reader")

    def test_controls_require_both_colors_and_exact_ppm_geometry(self):
        frame = screen("welcome")
        self.assertTrue(app.matches(frame, "welcome"))
        self.assertFalse(app.matches(frame, "continue"))
        for point in (pixel(49, 518), pixel(41, 245) + 2):
            frame[point] += 4
            self.assertTrue(app.matches(frame, "welcome"))
            frame[point] += 1
            self.assertFalse(app.matches(frame, "welcome"))
            frame[point] -= 5
        frame[1] = ord("5")
        self.assertFalse(app.matches(frame, "welcome"))
        frame[1] = ord("6")
        frame.pop()
        self.assertFalse(app.matches(frame, "welcome"))

    def test_black_startup_is_not_a_lock_screen(self):
        frame = screen("lock")
        self.assertFalse(app.matches(frame, "lock"))
        frame[pixel(0, 50):pixel(0, 50) + 1500] = b"\xff" * 1500
        self.assertFalse(app.matches(frame, "lock"))
        offset = pixel(0, 300)
        frame[offset:offset + 1200] = b"\xff" * 1200
        self.assertFalse(app.matches(frame, "lock"))
        frame[offset + 1200:offset + 1203] = b"\xff" * 3
        self.assertTrue(app.matches(frame, "lock"))

    def test_start_and_message_field_ignore_the_background(self):
        frame = screen("start")
        left, right = pixel(48, 591), pixel(228, 596)
        self.assertEqual(frame[left:left + 3], bytes.fromhex("5adead"))
        self.assertEqual(frame[right:right + 3], bytes.fromhex("5adead"))
        for color in ("0b1522", "ffffff"):
            background = pixel(14, 90)
            frame[background:background + 3] = bytes.fromhex(color)
            self.assertTrue(app.matches(frame, "start"))
            self.assertFalse(app.matches(frame, "message field"))
        frame[left:left + 3] = bytes.fromhex("0d1c2b")
        self.assertFalse(app.matches(frame, "start"))
        self.assertFalse(app.matches(frame, "message field"))
        frame[right:right + 3] = bytes.fromhex("203044")
        self.assertTrue(app.matches(frame, "message field"))

    def test_wait_clears_missed_matched_and_timed_out_frames(self):
        miss, hit = bytearray(b"partial"), screen("answer")
        self.monitor.capture.side_effect = [miss, hit]
        self.phone.wait_for("answer")
        self.assertFalse(miss or hit)
        self.assertEqual(self.monitor.capture.call_args_list, [call("work", ppm=True)] * 2)
        frames = []

        def capture(*args, **kwargs):
            frames.append(bytearray(b"partial"))
            return frames[-1]

        self.monitor.capture.side_effect = capture
        start = self.clock.now
        with self.assertRaisesRegex(app.ScreenTimeout, "^answer$"):
            self.phone.wait_for("answer", delay=0)
        self.assertTrue(14 <= self.clock.now - start < 15)
        self.assertTrue(frames and not any(frames))

    def test_qr_capture_is_cleared_even_on_decoder_error(self):
        first, last = bytearray(b"synthetic"), bytearray(b"synthetic")
        self.monitor.capture.side_effect = [first, last]
        with patch.object(app.mac, "decode", side_effect=[b"test", ValueError]):
            self.assertEqual(self.phone.read(), b"test")
            with self.assertRaises(ValueError):
                self.phone.read()
        self.assertFalse(first or last)


OTHER = bytes(range(32)).hex()
SESSION = "0123456789abcdef"


def voice(state, number):
    return dict(type="voice", peer=OTHER, state=state, session=SESSION, call=number, muted=False)


def frame(seq, number=1):
    return dict(type="voice_frame", session=SESSION, call=number, seq=seq, data=app.pattern(83))


def peer(*events):
    # Use the runner's strict field/type checks on a scripted event queue.
    client = art.Peer.__new__(art.Peer)
    client.label = "offline"
    client.id = "a" * 64
    client.event = Mock(side_effect=events)
    client.send = Mock()
    client.stop = Mock()
    return client


class DeskAudio(unittest.TestCase):
    def setUp(self):
        self.clock = self.enterContext(patch.object(app, "time", Clock()))
        self.enterContext(redirect_stdout(io.StringIO()))

    def active(self, *events):
        client = peer(voice("ready", 0), voice("dialing", 1), voice("active", 1), *events)
        audio = app.Audio(client, OTHER, True)
        audio.state("dialing")
        audio.state("active")
        return audio

    def test_exact_distinct_pcm_and_sequence_gaps(self):
        for factor in (83, 97):
            pcm = base64.b64decode(app.pattern(factor), validate=True)
            self.assertEqual(struct.unpack("<320h", pcm), tuple(i * factor % 511 - 255 for i in range(320)))
        self.assertNotEqual(app.pattern(83), app.pattern(97))
        audio = self.active()
        incoming = iter([frame(0), frame(3)])
        audio.peer.poll = lambda: next(incoming, None)
        self.assertEqual(app.media(audio, 1), 2)
        self.assertEqual(audio.seq, 3)
        self.assertTrue(40 <= audio.peer.send.call_count <= 50)
        expected = call("voice_frame", session=SESSION, call=1, data=app.pattern(97))
        self.assertEqual(audio.peer.send.call_args_list, [expected] * audio.peer.send.call_count)

    def test_bad_stale_or_reflected_frames_fail(self):
        for edit in (dict(seq=0), dict(seq=False), dict(call=True), dict(call=2), dict(session="a" * 16),
                     dict(type="voice"), dict(data=[]), dict(data=""), dict(data=app.pattern(97))):
            audio = self.active()
            audio.peer.poll = Mock(side_effect=[frame(0), frame(1) | edit])
            with self.subTest(field=next(iter(edit))), self.assertRaises(art.Failure):
                app.media(audio, 1)

    def test_stalled_sender_fails_even_if_no_frames_are_expected(self):
        audio = self.active()
        audio.peer.poll = lambda: self.clock.sleep(1)
        with self.assertRaises(ValueError):
            app.media(audio, .55)

    def test_hang_up_drains_only_bounded_matching_frames_before_ready(self):
        audio = self.active(frame(7), voice("ended", 1), voice("ready", 0))
        app.hang_up(audio)
        audio.peer.send.assert_called_once_with("voice_end", session=SESSION, call=1)
        self.assertEqual((audio.call, audio.seq), (0, -1))
        with self.assertRaises(art.Failure):
            app.hang_up(self.active(frame(0, 2)))
        with self.assertRaises(RuntimeError):
            app.hang_up(self.active(*(frame(i) for i in range(72))))

    def test_terminal_identity_type_and_state_must_match(self):
        for event in ({}, *(voice("ended", 1) | edit for edit in (
                dict(call=True), dict(call=1.0), dict(call=2), dict(session="b" * 16),
                dict(peer="a" * 64), dict(muted=0), dict(muted=True), dict(state="active")))):
            with self.subTest(event=event), self.assertRaises(ValueError):
                app.hang_up(self.active(event, voice("ready", 0)))

    def test_both_calls_require_delivery_and_no_leak_during_mute(self):
        # The second sample drains in-flight frames before testing mute.
        for counts in ([24], [25, 3, 1], [25, 3, 0, 14], [25, 3, 0, 15, 19]):
            with self.subTest(counts=counts), patch.object(app, "media", side_effect=counts), \
                    patch.object(app, "hang_up"), self.assertRaises(ValueError):
                app.calls(Mock(), Mock())


class DeskRun(unittest.TestCase):
    args = ["boot", "pack", "digest", "tools"]

    def setUp(self):
        def replace(obj, name, *args, **kwargs):
            return self.enterContext(patch.object(obj, name, *args, **kwargs))

        self.out = self.enterContext(redirect_stdout(io.StringIO()))
        self.enterContext(redirect_stderr(io.StringIO()))
        replace(app, "time", Clock())
        replace(app, "os")
        replace(app, "resource")
        self.signals = replace(app, "signal")
        replace(sys, "platform", "darwin")
        self.accelerator = replace(app.mac.preview, "accelerator", return_value="hvf")
        self.validate = replace(app.mac, "reader_path")
        self.running = replace(app.mac, "running")
        self.session = Mock()
        self.session.done.is_set.return_value = False
        self.running.return_value.__enter__.return_value = ("work", Mock(), self.session)
        self.client = replace(app, "ApplePeer")
        self.phone = replace(app, "Phone").return_value
        self.media = replace(app, "media", side_effect=[25, 3, 0, 15, 20])
        self.raw = b"mm1." + base64.urlsafe_b64encode(bytes.fromhex(OTHER) + b"\x0a\x4d\x00\x01\x9c\x40" + bytes(16))
        self.phone.invite.return_value = self.raw
        self.session.share.return_value = app.mac.host_chat._local_invite(self.raw.decode(), 51011)

    def run_script(self, silent):
        connecting = dict(type="connecting", peer=OTHER)
        events = [connecting, dict(type="disconnected", reason="declined"), connecting,
                  dict(type="connected", peer=OTHER)]
        if silent:
            events.append(voice("ready", 0))
        events.extend([dict(type="delivered", tag=1), dict(type="message", peer=OTHER, text="hello from the phone")])
        if silent:
            for number, initial in enumerate(("dialing", "ringing"), 1):
                events.extend([voice(initial, number), voice("active", number), frame(0, number),
                               voice("ended", number), voice("ready", 0)])
        client = peer(*events, dict(type="disconnected", reason="ended"))
        self.client.return_value = client
        app.main(self.args + (["--silent-calls"] if silent else []))
        binary = "ApplePeerVoice" if silent else "ApplePeerText"
        self.validate.assert_has_calls([call(Path("tools/read-invite")), call(Path("tools") / binary)])
        self.running.assert_called_once_with(Path("boot"), Path("pack"), "digest", headless=True)
        self.assertIs(self.client.call_args.kwargs["voice"], silent)
        self.session.share.assert_called_once_with(self.raw)
        self.assertEqual(self.phone.tap.call_args_list[:2], [call(79, 590), call(208, 590)])
        self.phone.reply.assert_called_once_with("hello from the phone")
        self.assertEqual(client.send.call_args_list[:2], [call("connect", invite=self.session.share.return_value)] * 2)
        client.send.assert_called_with("disconnect")
        client.stop.assert_called_once_with()
        self.signals.alarm.assert_called_with(0)
        for private in (SESSION, self.raw.decode(), self.session.share.return_value, OTHER, "hello from the phone"):
            self.assertNotIn(private, self.out.getvalue())
        return client

    def test_text_default_has_no_voice(self):
        client = self.run_script(False)
        self.media.assert_not_called()
        self.assertEqual([entry.args[0] for entry in client.send.call_args_list],
                         ["connect", "connect", "send", "disconnect"])

    def test_silent_call_round_trip(self):
        client = self.run_script(True)
        self.assertEqual(self.phone.tap.call_args_list[2:],
                         [call(205, 128), call(81, 129), call(81, 129), call(241, 105)])
        self.assertEqual([entry.args[0] for entry in client.send.call_args_list[3:-1]],
                         ["voice_call", "voice_end", "voice_accept", "voice_end"])
        self.assertEqual(self.media.call_count, 5)

    def test_guard_runs_before_readers_or_guest_start(self):
        for platform, accelerator in (("linux", "hvf"), ("darwin", "tcg")):
            self.accelerator.return_value = accelerator
            with patch.object(sys, "platform", platform), self.assertRaises(SystemExit) as error:
                app.main(self.args)
            self.assertEqual(error.exception.code, 2)
        self.validate.assert_not_called()
        self.running.assert_not_called()
        self.client.assert_not_called()

    def test_unexpected_peer_and_screen_timeout_exit_cleanly(self):
        self.client.return_value = peer()
        self.client.return_value.id = OTHER
        with self.assertRaisesRegex(SystemExit, "^Check failed"):
            app.main(self.args)
        self.client.return_value.send.assert_not_called()
        self.phone.enroll.side_effect = app.ScreenTimeout("unlock")
        with self.assertRaisesRegex(SystemExit, "timed out at unlock"):
            app.main(self.args)
        self.assertEqual(self.running.return_value.__exit__.call_count, 2)
        self.signals.alarm.assert_called_with(0)
