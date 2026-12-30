# SPDX-License-Identifier: GPL-2.0-only
"""Offline fixtures for the compact, two-guest graphical check."""
from contextlib import redirect_stderr, redirect_stdout
import io
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, call, patch


with patch.object(sys, "path", [str(Path(__file__).resolve().parents[1]), *sys.path]):
    from compact import check_pair as pair


def row(label, x, y, w=30, h=30, level=5):
    return f"{level}\t1\t2\t3\t4\t5\t{x}\t{y}\t{w}\t{h}\t95\t{label}\n".encode()


def chat(first):
    return {"connected": [(52, 162)], "green": [(220, 206) if first else (39, 206)],
            "river": [(253, 203) if first else (72, 203)], "blue": [(36, 254) if first else (217, 239)],
            "ocean": [(67, 255) if first else (248, 241)], "delivered": [(244, 219 if first else 256)]}


class Labels(unittest.TestCase):
    def test_known_labels_only_with_valid_word_boxes(self):
        wire = (row("Connect.", 525, 1140) + row("CONNECT", 525, 345)
                + row("private", 200, 200) + row("received", "x", 10)
                + row("on", 2, 2, level=4) + row("call", -2, 50)
                + row("tap", 1060, 100) + row("silent", 1, 1, h=0)
                + row("test", 30, 2398) + b"\xff\n")
        self.assertEqual(pair.labels(wire), {"connect": [(144, 308), (144, 96)]})

    def test_banner_is_not_the_connect_button(self):
        seen = {"connect": [(158, 95)], "exchanged": [(85, 95)], "invites": [(39, 95)]}
        self.assertFalse(pair.exchanged(seen))
        seen["tap"] = [(125, 96)]
        self.assertTrue(pair.exchanged(seen))
        self.assertFalse(pair.sharing(seen))
        start = {"exchange": [(101, 225)], "invites": [(195, 225)], "connect": [(144, 272)]}
        self.assertTrue(pair.sharing(start))
        self.assertFalse(pair.exchanged(start))

    def test_both_messages_and_a_receipt_on_the_correct_side(self):
        for first in (True, False):
            seen = chat(first)
            self.assertTrue(pair.delivered(seen, first))
            text = {label: [(x, y - 65) for x, y in positions] for label, positions in seen.items()}
            self.assertTrue(pair.delivered(text, first))
            self.assertFalse(pair.delivered(seen, not first))
            for label in seen:
                self.assertFalse(pair.delivered({**seen, label: []}, first))
            for pos in [(248, 204), (50, 219), (244, 256 if first else 219)]:
                self.assertFalse(pair.delivered({**seen, "delivered": [pos]}, first))

    def test_call_requires_receive_status_and_idle_requires_hangup(self):
        seen = {key: [(x, 96)] for key, x in
                zip("on call test frames received".split(), (31, 54, 81, 114, 158))}
        self.assertTrue(pair.receiving(seen))
        for label in seen:
            self.assertFalse(pair.receiving({**seen, label: []}))
        ready = {"silent": [(40, 110)], "preview": [(73, 110)], "connected": [(52, 162)]}
        self.assertTrue(pair.idle(ready))
        self.assertFalse(pair.idle({**ready, **seen}))
        self.assertFalse(pair.idle({**ready, "connected": []}))

    def test_invalid_frames_skip_ocr_and_all_frames_are_cleared(self):
        phone = Mock(work=Path("/tmp"))
        for valid in (False, True):
            frame = bytearray(pair.desk.HEADER)
            if valid:
                frame.extend(bytes(1080 * 2400 * 3))
            phone.monitor.capture.return_value = frame
            with patch.object(pair.subprocess, "run", side_effect=OSError) as invoke:
                with self.assertRaises(OSError if valid else ValueError):
                    pair.read(phone, "/bin/reader")
                self.assertEqual(invoke.call_count, int(valid))
                self.assertEqual(frame, bytearray())
                if valid:
                    self.assertIs(invoke.call_args.kwargs["stderr"], pair.subprocess.DEVNULL)
                    self.assertNotIn("HOME", invoke.call_args.kwargs["env"])


class Pair(unittest.TestCase):
    def test_accept_and_type_both_directions_before_optional_voice(self):
        for voice in (False, True):
            a, b = Mock(), Mock()
            with patch.object(pair, "expect") as check, redirect_stdout(io.StringIO()):
                pair.exercise((a, b), "/reader", voice)
            for phone in (a, b):
                phone.enroll.assert_called_once_with(check_reader=False)
                self.assertIn(call("preview connect"), phone.wait_for.call_args_list)
            a.reply.assert_called_once_with("green river")
            b.reply.assert_called_once_with("blue ocean")
            self.assertIn(call(141, 309), a.tap.call_args_list)
            self.assertIn(call(195, 590), b.tap.call_args_list)
            self.assertEqual(call(241, 105) in a.tap.call_args_list, voice)
            self.assertEqual(call(201, 129) in b.tap.call_args_list, voice)
            self.assertEqual(check.call_count, 10 if voice else 6)
            if voice:
                for event, first in zip(check.call_args_list[-2:], (True, False)):
                    verify = event.args[2]
                    after = {**chat(first), "silent": [(37, 109)], "preview": [(73, 110)]}
                    self.assertTrue(verify(after))
                    self.assertFalse(verify({**after, "blue": []}))
                    self.assertFalse(verify({**after, "frames": [(114, 96)]}))

    def test_exchange_timeout_stops_before_any_acceptance(self):
        a, b = Mock(), Mock()
        with patch.object(pair, "expect", side_effect=[None, None, pair.desk.ScreenTimeout("banner")]), \
                redirect_stdout(io.StringIO()), self.assertRaises(pair.desk.ScreenTimeout):
            pair.exercise((a, b), "/reader", True)
        for phone in (a, b):
            self.assertNotIn(call(141, 309), phone.tap.call_args_list)
            self.assertNotIn(call(195, 590), phone.tap.call_args_list)
            phone.reply.assert_not_called()

    def test_first_child_stopped_if_second_launch_fails(self):
        child = Mock()
        with patch.object(pair.preview, "require_private"), patch.object(pair.preview, "wait_for_link"), \
                patch.object(pair.desk.mac, "Monitor"), patch.object(pair.preview, "stop") as stop, \
                patch.object(pair.subprocess, "Popen", side_effect=[child, OSError]) as launch:
            with self.assertRaises(OSError):
                pair.run(Path("/boot"), "/reader", False)
        stop.assert_called_once_with([child])
        child.stdin.close.assert_called_once_with()
        child.stdout.close.assert_called_once_with()
        first, second = launch.call_args_list
        self.assertEqual(first.kwargs["cwd"], second.kwargs["cwd"])
        self.assertFalse(first.kwargs["cwd"].exists())
        for entry in (first, second):
            args = entry.args[0]
            self.assertIn("addr.type=unix", args[args.index("-netdev") + 1])
            self.assertEqual(args[-2:], ["-qmp", "stdio"])
            self.assertEqual(args[args.index("-display") + 1], "none")

    def test_failure_does_not_leak_guest_data(self):
        output = io.StringIO()
        with patch.object(pair.preview, "accelerator", return_value="hvf"), \
                patch.object(pair.shutil, "which", return_value="/test/reader"), \
                patch.object(pair, "run", side_effect=ValueError("private guest data")), \
                patch.object(pair.os, "umask"), patch.object(pair.resource, "setrlimit"), \
                patch.object(pair.signal, "signal"), patch.object(pair.signal, "alarm") as alarm, \
                redirect_stdout(output), redirect_stderr(output):
            with self.assertRaises(SystemExit) as caught:
                pair.main(["/boot"])
        self.assertNotIn("private", str(caught.exception) + output.getvalue())
        self.assertEqual(alarm.call_args_list, [call(300), call(0)])
