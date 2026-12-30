# SPDX-License-Identifier: GPL-2.0-only
"""Offline fixtures only. Never launch a helper or access the network."""

import base64
from collections import deque
from contextlib import redirect_stderr
import importlib.util
import io
from pathlib import Path
import unittest
from unittest.mock import MagicMock, Mock, patch


path = Path(__file__).resolve().parents[1] / "chat/tests/relay_voice.py"
spec = importlib.util.spec_from_file_location("relay_voice_check", path)
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)
Failure = check.voice.Failure


def endpoint():
    host = "synthetic.relay.n0.iroh.link"
    raw = bytes(48) + f"https://{host}./".encode()
    invite = "mmr1." + base64.urlsafe_b64encode(raw).decode().rstrip("=")
    return dict(type="ready", profile="relay", id="00"*32, relay=host, invite=invite)


class GuardTests(unittest.TestCase):
    def test_arguments_require_paths_and_explicit_authorization(self):
        with patch.object(check.Path, "resolve") as resolve, patch.object(check, "exercise") as run:
            for flags in ([], ["helper"], ["helper", "--use-public"], ["--use-public-relays"],
                          ["helper", "--with-text-fallback"], ["helper", "--unexpected-private"]):
                errors = io.StringIO()
                with redirect_stderr(errors), self.assertRaises(SystemExit) as result:
                    check.main(flags)
                self.assertEqual(result.exception.code, 2)
                self.assertNotIn("unexpected-private", errors.getvalue())
            resolve.assert_not_called()
            run.assert_not_called()

    def test_ready_binds_relay_identity_and_invite(self):
        check.ready(endpoint())
        for change in (dict(profile="local"), dict(id="11"*32), dict(addr="direct"),
                       dict(relay="another.relay.n0.iroh.link"), dict(invite="mm1.invalid")):
            with self.assertRaises(Failure):
                check.ready(endpoint() | change)

    def test_private_launch_and_separate_voice_opt_in(self):
        for enabled in (False, True):
            with (patch.object(check.subprocess, "Popen") as launch,
                  patch.object(check.RelayPeer, "receive", return_value=endpoint()),
                  patch.object(check.RelayPeer, "send") as send):
                check.RelayPeer(Mock(), "fixture", "scratch", audio=enabled)
                expected = {"dir": "scratch", "profile": "relay"}
                if enabled:
                    expected["relay_voice"] = True
                send.assert_called_once_with("start", **expected)
                options = launch.call_args.kwargs
                self.assertEqual(options["cwd"], "scratch")
                self.assertEqual(options["env"]["HOME"], "scratch")
                self.assertEqual(options["stderr"], check.subprocess.DEVNULL)

    def test_mixed_preflight_reuses_only_the_second_scratch_dir(self):
        a, plain, b = Mock(), Mock(), Mock()
        left, right = Path("/fixture/one"), Path("/fixture/two")
        dirs = [MagicMock(), MagicMock()]
        for directory, location in zip(dirs, (left, right)):
            directory.__enter__.return_value = location
        with (patch.object(check.tempfile, "TemporaryDirectory", side_effect=dirs),
              patch.object(check.Path, "resolve", lambda p, **kw: p),
              patch.object(check, "RelayPeer", side_effect=[a, plain, b]) as launch,
              patch.object(check, "connect") as connect,
              patch.object(check, "call") as call,
              patch.multiple(check.voice, chat=Mock(), disconnect=Mock())):
            check.exercise("first", "second", True)
        self.assertEqual([(c.args[1:], c.kwargs["audio"]) for c in launch.call_args_list],
                         [(("first", left), True), (("second", right), False),
                          (("second", right), True)])
        self.assertEqual([c.args for c in connect.call_args_list], [(a, plain), (a, b)])
        self.assertEqual([c.args for c in call.call_args_list], [(a, b, 1), (b, a, 2)])
        a.control.assert_any_call("unavailable", fresh=True)
        for p in (a, plain, b):
            p.stop.assert_called_once_with()


class MediaTests(unittest.TestCase):
    def test_lossy_audio_matches_only_its_source(self):
        samples = check.samples(1, 0, 1, 1)
        quantized = [round(x / 512)*512 for x in samples]
        self.assertTrue(check.similar(samples, quantized))
        for args in ((2, 0, 1, 1), (1, 1, 1, 1), (1, 0, 2, 1), (1, 0, 1, 2)):
            self.assertFalse(check.similar(check.samples(*args), quantized))
        self.assertFalse(check.similar(samples, [0]*320))

    def test_delayed_pre_mute_frame_allowed_but_leak_fails(self):
        stream = check.Stream()
        before = stream.packet(1, 0, 0, 0)
        probe = stream.packet(1, 0, 1, 0)
        stream.accept(0, before)
        with self.assertRaises(Failure):
            stream.accept(1, probe)

    def test_loss_is_allowed_but_replay_and_late_frames_fail(self):
        stream = check.Stream()
        with patch.object(check, "monotonic", return_value=0) as now:
            first, second, third = (stream.packet(1, 0, 0, i) for i in range(3))
            stream.accept(1, second)
            for seq, data in ((2, first), (2, second), (1, third)):
                with self.assertRaises(Failure):
                    stream.accept(seq, data)
            now.return_value = check.MAX_DELAY + .01
            with self.assertRaises(Failure):
                stream.accept(2, third)

    def test_bidirectional_call_requires_both_text_and_mute(self):
        for fault in (None, "lost delivery", "mute leak", "no resume"):
            with self.subTest(fault=fault):
                run = Simulation(fault)
                if fault:
                    with self.assertRaises(Failure):
                        run.call()
                else:
                    run.call()
                    self.assertEqual(run.frames, [2*check.TICKS, 3*check.TICKS])


class Simulation:
    """Deliver synthetic stdio events under a virtual clock."""

    def __init__(self, fault):
        self.fault = fault
        self.queue = deque()
        self.now = 0
        self.frames = [0, 0]

    def events(self, peers, until):
        while self.queue:
            yield self.queue.popleft()
        self.now = until

    def peer(self, side):
        p = Mock(id=side, session=str(side), call=1)
        p.muted = False

        def send(action, tag, text):
            self.queue.append((p.other, dict(type="message", peer=p.id, tag=tag, text=text)))
            if self.fault != "lost delivery":
                self.queue.append((p, dict(type="delivered", tag=tag)))

        def command(action, **args):
            if action == "mute":
                p.muted = args["muted"] or self.fault == "no resume"
                self.queue.append((p, dict(type="voice", state="active", peer=p.other.id,
                                           session=p.session, call=p.call, **args)))
            if action == "frame" and (not p.muted or self.fault == "mute leak"):
                self.queue.append((p.other, dict(type="voice_frame", session=p.other.session,
                                                 call=p.call, seq=self.frames[side], **args)))
                self.frames[side] += 1

        p.send = send
        p.voice = command
        return p

    def call(self):
        a, b = self.peer(0), self.peer(1)
        a.other, b.other = b, a
        with (patch.object(check, "monotonic", lambda: self.now),
              patch.multiple(check.voice, events=self.events, ring=Mock(), quiet=Mock(),
                             answer=Mock(), ended=Mock())):
            check.call(a, b, 1)


if __name__ == "__main__":
    unittest.main()
