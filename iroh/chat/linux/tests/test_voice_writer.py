# SPDX-License-Identifier: GPL-2.0-only
"""Reproduce stalled pipes and races after dequeue without starting a helper."""

from collections import deque
import json
from pathlib import Path
import queue
import sys
import threading
import unittest
from unittest.mock import MagicMock, Mock, patch

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1])]
import chat  # noqa: E402
import voice_lab as lab  # noqa: E402
from test_voice_lab import PEER, SESSION, event, frame  # noqa: E402


class WriterTests(unittest.TestCase):
    def setUp(self):
        self.os = self.enterContext(patch.object(lab, "os"))
        self.os.fpathconf.return_value = 4096
        self.os.write.side_effect = lambda fd, line: len(line)
        self.poller = self.enterContext(patch.object(lab.select, "poll")).return_value
        self.clock = self.enterContext(patch.object(lab.time, "monotonic_ns", return_value=1_000_000_000))
        self.endpoint = object.__new__(chat.Endpoint)
        self.endpoint.voice_enabled = True
        self.endpoint.closed = threading.Event()
        self.endpoint.failed = threading.Event()
        self.endpoint.process = MagicMock()
        stream = self.endpoint.process.stdin.__enter__.return_value
        stream.fileno.return_value = 73
        self.endpoint.inbox = lab.Mailbox(128)
        self.box = self.endpoint.outbox = lab.Mailbox(32)

    def drain(self, after_first=None):
        original = self.box._take

        def take():
            nonlocal after_first
            try:
                pending = original(False)
            except queue.Empty:
                return 0, 0, None
            if after_first:
                callback, after_first = after_first, None
                callback()
            return pending

        with patch.object(self.box, "_take", side_effect=take):
            self.endpoint._writer()
        self.os.set_blocking.assert_called_with(73, False)
        self.os.fpathconf.assert_called_with(73, "PC_PIPE_BUF")

    def packet(self, call=7, lifetime=80_000_000):
        value = frame(call=call)
        del value["seq"]
        value["expires_ns"] = self.clock.return_value + lifetime
        return value

    def test_internet_voice_uses_mailboxes_and_serializes_one_explicit_start(self):
        for profile in ("relay", "peer"):
            with (
                self.subTest(profile=profile),
                patch.object(chat, "identity_dir", return_value="/test/relay") as directory,
                patch.object(chat.subprocess, "Popen"),
                patch.object(chat.threading, "Thread"),
            ):
                self.os.write.reset_mock()
                endpoint = chat.Endpoint("/helper", relay_voice=True, **{profile: True})
                directory.assert_called_once_with(relay=True)
                self.assertIs(endpoint.voice_enabled, True)
                self.assertIsInstance(endpoint.inbox, lab.Mailbox)
                self.assertIsInstance(endpoint.outbox, lab.Mailbox)
                endpoint.outbox.put(None)
                endpoint._writer()
                self.os.write.assert_called_once()
                line = bytes(self.os.write.call_args.args[1])
                self.assertTrue(line.endswith(b"\n"))
                request = json.loads(line)
                self.assertIs(request.pop("relay_voice"), True)
                self.assertEqual(request, dict(type="start", dir="/test/relay", profile=profile))
                endpoint.stop()

    def test_invalidation_after_pop_drops_old_generation_even_when_control_already_cleared(self):
        self.box.put(self.packet())
        current = self.packet(call=9)

        def replace():
            self.endpoint.discard_audio()
            self.box.put(current)

        self.drain(replace)
        self.os.write.assert_called_once()
        self.assertEqual(json.loads(self.os.write.call_args.args[1]), current)
        self.assertFalse(self.endpoint.failed.is_set())

    def test_real_mute_and_end_after_pop_never_submit_pcm(self):
        for action in ("mute", "end"):
            with self.subTest(action=action):
                factory = Mock()
                voice = lab.Voice(self.endpoint, PEER, factory, deque(maxlen=16))
                voice.focus(True)
                voice.event(event("ready", 0))
                voice.place()
                self.box.get_nowait()
                voice.event(event("dialing"))
                voice.event(event("active"))
                self.box.put(self.packet())
                self.os.write.reset_mock()
                self.drain(voice.toggle_mute if action == "mute" else voice.end)
                self.os.write.assert_called_once()
                command = json.loads(bytes(self.os.write.call_args.args[1]))
                self.assertEqual(command["type"], "voice_" + action)
                self.assertEqual(command["call"], 7)
                self.assertNotIn("data", command)
                self.assertFalse(self.endpoint.failed.is_set())
                voice.close()

    def test_stale_frame_after_pop_dropped_for_either_age_limit(self):
        for lifetime, delay in ((80_000_000, 60_000_000), (20_000_000, 20_000_000)):
            self.box.put(self.packet(lifetime=lifetime))
            self.drain(lambda: setattr(self.clock, "return_value", self.clock.return_value + delay))
            self.os.write.assert_not_called()
            self.assertFalse(self.endpoint.failed.is_set())

    def test_pipe_backpressure_drops_frame_once_without_poll_or_retry(self):
        self.box.put(self.packet())
        end = {"type": "voice_end", "session": SESSION, "call": 7}

        def congested(fd, data):
            if self.os.write.call_count == 1:
                self.box.put(end)
                raise BlockingIOError
            return len(data)

        self.os.write.side_effect = congested
        self.drain()
        self.assertEqual(self.os.write.call_count, 2)
        self.assertEqual(json.loads(bytes(self.os.write.call_args.args[1])), end)
        self.poller.poll.assert_not_called()
        self.assertFalse(self.endpoint.failed.is_set())

    def test_large_text_has_no_interleaved_control_or_audio(self):
        text = {"type": "send", "text": "x" + "\t" * 4095, "tag": 1}
        end = {"type": "voice_end", "session": SESSION, "call": 7}
        self.box.put(text)
        self.box.put(self.packet())
        sent = bytearray()

        def partial(fd, data):
            if self.os.write.call_count == 2:
                raise BlockingIOError
            sent.extend(data[:1024])
            return min(len(data), 1024)

        def on_wait(timeout):
            self.assertLessEqual(timeout, 20)
            self.box.discard_audio()
            self.box.put(end)

        self.os.write.side_effect = partial
        self.poller.poll.side_effect = on_wait
        self.drain()
        self.poller.poll.assert_called_once()
        self.assertEqual([json.loads(line) for line in sent.splitlines()], [text, end])
        self.assertFalse(self.endpoint.failed.is_set())

    def test_stuck_reliable_control_fails_helper_at_total_deadline(self):
        self.box.put({"type": "voice_end", "session": SESSION, "call": 7})
        self.clock.return_value += lab.CONTROL_LIMIT_NS - 1_000_000
        self.os.write.side_effect = BlockingIOError
        self.poller.poll.side_effect = lambda _: setattr(self.clock, "return_value", self.clock.return_value + 1_000_000)
        self.drain()
        self.poller.poll.assert_called_once_with(1)
        self.assertTrue(self.endpoint.failed.is_set())
        self.assertEqual(list(self.endpoint.events()), [{"type": "stopped"}])
        self.endpoint.process.stdin.__exit__.assert_called_once()

    def test_no_partial_frame_on_small_pipe_and_no_continuation_after_short_write(self):
        self.box.put(self.packet())
        self.os.fpathconf.return_value = 512
        self.drain()
        self.os.write.assert_not_called()
        self.assertTrue(self.endpoint.failed.is_set())
        self.endpoint.failed.clear()
        self.os.fpathconf.return_value = 4096
        self.os.write.side_effect = lambda fd, data: 1
        self.box.put(self.packet())
        self.drain()
        self.os.write.assert_called_once()
        self.assertTrue(self.endpoint.failed.is_set())


if __name__ == "__main__":
    unittest.main()
