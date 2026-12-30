# SPDX-License-Identifier: GPL-2.0-only
"""Offline checks for the two loopback fixtures. No devices or network interfaces."""
import base64
import importlib.util
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch

source = Path(__file__).resolve().parents[1] / "chat/tests/art/apple_art.py"
spec = importlib.util.spec_from_file_location("apple_art", source)
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)


def ticket(address=b"\x7f\0\0\1", port=48888, key=b"B" * 32):
    raw = key + address + port.to_bytes(2, "big") + bytes(16)
    return b"mm1." + base64.urlsafe_b64encode(raw)


class TestArtWire(unittest.TestCase):
    def setUp(self):
        self.peer = SimpleNamespace(id=(b"A" * 32).hex(), port=45555)

    def test_remote_loopback_only(self):
        self.assertEqual(runner.remote(ticket(), self.peer), ((b"B" * 32).hex(), 48888))
        for addr in (bytes(4), b"\x7f\0\0\2", b"\xc0\xa8\1\1", b"\xff" * 4):
            with self.assertRaises(runner.art.Failure):
                runner.remote(ticket(addr), self.peer)

    def test_reject_invalid_endpoints(self):
        for candidate in (ticket()[:-1], ticket() + b"!", b"mm2." + ticket()[4:],
                          ticket()[:11] + b"=" + ticket()[12:], ticket(port=0),
                          ticket(port=1023), ticket(port=self.peer.port), ticket(key=b"A" * 32)):
            with self.assertRaises(runner.art.Failure):
                runner.remote(candidate, self.peer)
        self.peer.port = 443
        with self.assertRaises(runner.art.Failure):
            runner.remote(ticket(), self.peer)

    def test_ready_matches_advertised_destination(self):
        peer = runner.art.Peer.__new__(runner.art.Peer)
        ready = dict(id=(b"B" * 32).hex(), invite=ticket().decode(), addr="127.0.0.1:48888")
        peer.accept_ready(ready)
        self.assertEqual(peer.port, 48888)
        for edit in (dict(addr="127.0.0.1:48889"), dict(id=self.peer.id),
                     dict(relay="example.invalid"), dict(invite=ticket(port=0).decode())):
            with self.assertRaises(runner.art.Failure):
                peer.accept_ready(ready | edit)

    def test_pipes_only_and_truncated_read(self):
        rx, tx = os.pipe()
        self.addCleanup(os.close, rx)
        with os.fdopen(tx, "wb") as pipe, tempfile.TemporaryFile() as regular:
            runner.private_pipes(rx, pipe.fileno())
            for pair in ((rx, regular.fileno()), (regular.fileno(), tx)):
                with self.assertRaises(runner.art.Failure):
                    runner.private_pipes(*pair)
            runner.write(tx, b"abcdef")
            self.assertEqual(runner.read(rx, 4), b"abcd")
        with self.assertRaises(runner.art.Failure):
            runner.read(rx, 3)

    def test_wire_modes_must_match_before_opening_a_socket(self):
        local = ticket(key=bytes.fromhex(self.peer.id), port=self.peer.port)
        self.peer.invite = local.decode("ascii")
        modes = [(False, False, b"MMT1"), (True, False, b"MMV2"),
                 (False, True, b"LMT1"), (True, True, b"LMV2")]
        with patch.object(runner.socket, "socket", side_effect=AssertionError("unexpected socket")):
            for voice, linux, header in modes:
                for _, _, remote_header in modes:
                    with self.subTest(header=header, remote=remote_header):
                        # A matching protocol reaches the self-invite check. All
                        # mismatches must fail before reading the remote invite.
                        failure = "distinct test endpoints" if header == remote_header else "link header"
                        with patch.object(runner, "private_pipes"), patch.object(runner, "write") as write, \
                                patch.object(runner, "read", side_effect=[remote_header, local]) as read:
                            with self.assertRaisesRegex(runner.art.Failure, failure):
                                runner.exercise(self.peer, True, 0, 1, voice=voice, linux=linux)
                            write.assert_called_once_with(1, header + local)
                            self.assertEqual(read.call_count, 2 if header == remote_header else 1)

    def test_poll_uses_each_peer_transport_and_rejects_nonobjects(self):
        peer = runner.art.Peer.__new__(runner.art.Peer)
        peer.label = "test"
        peer.process = SimpleNamespace(stdout=object())
        peer.write = Mock()
        peer.read = Mock(side_effect=[b"empty", b'{"type":"voice"}', b"[]", b'{"type":"voice_frame"}'])
        peer.command_pipe = True
        self.assertIsNone(peer.poll())
        self.assertEqual(peer.poll(), {"type": "voice"})
        with self.assertRaises(runner.art.Failure):
            peer.poll()
        peer.command_pipe = False
        with patch.object(runner.art.select, "select", side_effect=[([], [], []), ([peer.process.stdout], [], [])]):
            self.assertIsNone(peer.poll())
            self.assertEqual(peer.poll(), {"type": "voice_frame"})
        self.assertEqual(peer.write.call_args_list, [call(b"poll")] * 3)

    def test_voice_start_is_opt_in_on_each_transport(self):
        ready = dict(id=(b"B" * 32).hex(), invite=ticket().decode(), addr="127.0.0.1:48888")
        peer = runner.art.Peer
        with patch.object(runner.subprocess, "Popen"), patch.object(runner.tempfile, "TemporaryDirectory"), \
                patch.object(peer, "read", return_value=b"ok"), patch.object(peer, "expect", return_value=ready), \
                patch.object(peer, "write") as write:
            for voice in (False, True):
                runner.ApplePeer(Mock(), "unused", voice=voice)
                write.assert_called_once_with(b"start-voice" if voice else b"start")
                write.reset_mock()
                for android in (False, True):
                    peer(Mock(), [], android, voice=voice)
                    self.assertEqual(write.call_count, 1)
                    raw = write.call_args.args[0]
                    self.assertEqual(raw.startswith(b"start "), android)
                    command = json.loads(raw.removeprefix(b"start "))
                    folder = "/art-test" if android else "/cli-test"
                    if voice:
                        self.assertIs(command.pop("voice"), True)
                    self.assertEqual(command, dict(type="start", port=0, bind="127.0.0.1",
                                                   dir=runner.art.WORK + folder))
                    write.reset_mock()


class Clock:
    """Advance the frame schedule without sleeping or running a receiver."""
    now = 0.0

    def monotonic(self):
        return self.now

    def sleep(self, delay):
        self.now += delay


class TestArtVoice(unittest.TestCase):
    other = "b" * 64
    session = "0123456789abcdef"

    def control(self, state, number, muted=False):
        return dict(type="voice", peer=self.other, session=self.session, state=state, call=number, muted=muted)

    def peer(self, *events):
        # Keep Peer.expect's strict type and field checks in the loop.
        peer = runner.art.Peer.__new__(runner.art.Peer)
        peer.label = "test"
        peer.event = Mock(side_effect=events)
        peer.send = Mock()
        return peer

    def test_ready_and_call_identity(self):
        ready = self.control("ready", 0)
        for edit in (dict(muted=0), dict(muted="false"), dict(call=False), dict(peer="c" * 64),
                     dict(session=None), dict(session="A" * 16), dict(session="a" * 15)):
            with self.subTest(edit=edit), self.assertRaises(runner.art.Failure):
                runner.Audio(self.peer(ready | edit), self.other, True)
        ringing = self.control("ringing", 1)
        for edit in (dict(call=True), dict(call=1.0), dict(call=0), dict(call=2**31),
                     dict(session="f" * 16), dict(peer="c" * 64), dict(muted=0)):
            with self.subTest(edit=edit), self.assertRaises(runner.art.Failure):
                runner.Audio(self.peer(ready, ringing | edit), self.other, False).state("ringing")
        peer = self.peer(ready, ringing, self.control("ended", 1), ready, ringing)
        audio = runner.Audio(peer, self.other, False)
        for state in ("ringing", "ended", "ready"):
            audio.state(state)
        with self.assertRaisesRegex(runner.art.Failure, "fresh call"):
            audio.state("ringing")

    def test_foreign_malformed_and_duplicate_frames_do_not_count(self):
        peer = self.peer(self.control("ready", 0), self.control("dialing", 1), self.control("active", 1))
        audio = runner.Audio(peer, self.other, True)
        audio.state("dialing")
        audio.state("active")
        first, second = runner.frames(1, 0, False)[:2]
        pending = {first, second}
        frame = dict(type="voice_frame", session=self.session, call=1, seq=0, data=first)
        for edit in (dict(type="voice"), dict(session="0" * 16), dict(call=3), dict(call=True),
                     dict(seq=False), dict(seq=-1), dict(seq=2**32), dict(data=[]),
                     dict(data=runner.frames(1, 0, True)[0]), dict(data=runner.frames(1, 1, False)[0]),
                     dict(data=runner.frames(2, 0, False)[0])):
            with self.subTest(field=next(iter(edit))), self.assertRaises(runner.art.Failure):
                audio.receive(frame | edit, pending)
        self.assertEqual((audio.seq, len(pending)), (-1, 2))
        audio.receive(frame, pending)
        for edit in (dict(data=second), dict(seq=1)):
            with self.assertRaises(runner.art.Failure):
                audio.receive(frame | edit, pending)
        audio.receive(frame | dict(seq=1, data=second), pending)
        self.assertFalse(pending)

    def media(self, audio, wire, phase, count):
        incoming = runner.frames(1, phase, not audio.caller)[:count]
        events = iter(dict(type="voice_frame", session=self.session, call=audio.call,
                           seq=phase * runner.TICKS + tick, data=data)
                      for tick, data in enumerate(incoming))
        audio.peer.poll = lambda: next(events, None)
        with patch.object(runner, "time", Clock()):
            audio.media(wire, 1, phase)

    def test_decline_then_answer_and_prove_one_way_mute_and_resume(self):
        for caller in (False, True):
            with self.subTest(caller=caller):
                direction = "dialing" if caller else "ringing"
                ready = self.control("ready", 0)
                events = [ready, self.control(direction, 1), self.control("ended", 1), ready,
                          self.control(direction, 3), self.control("active", 3)]
                if caller:
                    events.extend([self.control("active", 3, True), self.control("active", 3)])
                peer = self.peer(*events, self.control("ended", 3), ready)
                wire = Mock()
                audio = runner.Audio(peer, self.other, caller)
                audio.begin(wire)
                dial = call("voice_call", session=self.session)
                self.assertEqual(peer.send.call_args_list, [dial, dial] if caller else [
                    call("voice_end", session=self.session, call=1),
                    call("voice_accept", session=self.session, call=3)])
                for phase in range(3):
                    peer.send.reset_mock()
                    self.media(audio, wire, phase, 0 if phase == 1 and not caller else runner.TICKS)
                    expected = []
                    if caller and phase:
                        expected.append(call("voice_mute", session=self.session, call=3, muted=phase == 1))
                    # Both sides supply all frames, even during the muted phase.
                    expected.extend(call("voice_frame", session=self.session, call=3, data=data)
                                    for data in runner.frames(1, phase, caller))
                    self.assertEqual(peer.send.call_args_list, expected)
                audio.end()
                self.assertEqual(audio.call, 0)
                self.assertEqual(wire.barrier.call_count, 8)

    def test_media_rejects_mute_leaks_and_missing_reverse_or_resumed_audio(self):
        for caller, phase, count, error in ((False, 1, 1, "unexpected audio"),
                                            (True, 1, 0, "audio loss"),
                                            (False, 2, runner.TICKS // 2 - 1, "audio loss")):
            with self.subTest(caller=caller, phase=phase):
                peer = self.peer(self.control("ready", 0), self.control("active", 1, True))
                audio = runner.Audio(peer, self.other, caller)
                audio.call = 1
                with self.assertRaisesRegex(runner.art.Failure, error):
                    self.media(audio, Mock(), phase, count)

    def test_disconnect_allows_only_matching_terminal_voice_event(self):
        voice = SimpleNamespace(session=self.session, other=self.other)
        closed = self.control("unavailable", 0)
        ended = dict(type="disconnected", reason="ended")
        runner.disconnect(self.peer(ended), voice)
        runner.disconnect(self.peer(closed, ended), voice)
        for edit in (dict(state="active"), dict(session="f" * 16), dict(peer="c" * 64),
                     dict(call=False), dict(call=1), dict(muted=0), dict(muted=True)):
            with self.subTest(edit=edit), self.assertRaises(runner.art.Failure):
                runner.disconnect(self.peer(closed | edit, ended), voice)
        with self.assertRaises(runner.art.Failure):
            runner.disconnect(self.peer(closed, ended), None)
