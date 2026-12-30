# SPDX-License-Identifier: GPL-2.0-only
"""Synthetic handover notifications only. All namespace operations are mocked."""

from contextlib import redirect_stderr, redirect_stdout
import importlib.util
import io
from pathlib import Path
import unittest
from unittest.mock import Mock, call, patch


spec = importlib.util.spec_from_file_location(
    "handover", Path(__file__).with_name("handover.py")
)
experiment = importlib.util.module_from_spec(spec)
spec.loader.exec_module(experiment)


def endpoint(identifier, route):
    cls = experiment.peer.Peer
    value = cls.__new__(cls)
    value.id = identifier
    value.route = route
    value.connected = True
    value.receipts = 0
    value.send = Mock()
    return value


def path(helper, route):
    return helper, dict(type="path", peer=helper.other.id, route=route)


class Handover(unittest.TestCase):
    def transition(self, scenario, target="relay"):
        route = "direct" if target == "relay" else "relay"
        a, b = endpoint("left", route), endpoint("right", route)
        a.other, b.other = b, a
        records = [
            (a, dict(type="delivered", tag=2)),
            (a, dict(type="message", peer=b.id, text="Received 🌏", tag=2)),
            (b, dict(type="message", peer=a.id, text="សួស្តី 🌿", tag=2)),
            (b, dict(type="delivered", tag=2)),
        ]
        stream = iter(scenario(a, b, records))
        output = io.StringIO()
        with (
            patch.object(experiment.peer, "raw_events", return_value=stream),
            redirect_stdout(output),
        ):
            experiment.transition(a, b, tag=2, target=target)
        self.assertEqual((a.receipts, b.receipts), (1, 1))
        for helper in (a, b):
            self.assertEqual(helper.send.call_count, 1)
            self.assertEqual(helper.send.call_args.args, ("send",))
            self.assertNotIn(helper.id, output.getvalue())
        return output.getvalue()

    def test_checking_and_receipts_can_interleave(self):
        def scenario(a, b, data):
            yield path(b, "checking")
            yield data[0]
            yield path(a, "relay")
            yield from data[1:]
            yield path(b, "relay")

        self.assertIn("direct=0 relay=2", self.transition(scenario))

    def test_both_selected_and_both_receipts_are_required(self):
        for broken in (
            lambda a, b, data: [path(a, "relay"), *data],
            lambda a, b, data: [path(a, "relay"), path(b, "relay"), *data[:-1]],
            lambda a, b, data: [data[0], *data],
            lambda a, b, data: [(a, {"type": "connected"}), *data],
            lambda a, b, data: [(b, {"type": "disconnected"}), *data],
        ):
            with self.assertRaises(experiment.Failed):
                self.transition(broken)

    def test_wrong_identity_is_rejected(self):
        with self.assertRaises(experiment.lab.voice.Failure):
            self.transition(lambda a, b, data: [(a, path(b, "relay")[1]), *data])

    def test_optional_recovery_is_observed_without_forcing_a_reconnect(self):
        self.assertIn(
            "direct=0 relay=2", self.transition(lambda a, b, data: data, "direct")
        )
        self.assertIn(
            "direct=2 relay=0",
            self.transition(
                lambda a, b, data: [*data, path(a, "direct"), path(b, "direct")],
                "direct",
            ),
        )

    def test_no_reregistration_even_when_total_client_count_is_constant(self):
        with patch.object(
            experiment.lab, "metrics", return_value=dict(accepts=5, disconnects=1)
        ):
            with self.assertRaises(experiment.Failed):
                experiment.continuous(
                    Mock(), Mock(), Mock(), dict(accepts=4, disconnects=0)
                )

    def test_restore_rechecks_namespace_before_either_rule_set(self):
        isolated = Mock(side_effect=ValueError)
        ip, udp = Mock(), Mock()
        with patch.multiple(experiment.lab, isolated=isolated, ip=ip, udp=udp):
            with self.assertRaises(ValueError):
                experiment.restore_udp()
            ip.assert_not_called()
            udp.assert_not_called()
            isolated.side_effect = None
            experiment.restore_udp()
        for version in ("-4", "-6"):
            ip.assert_any_call(
                version, "rule", "add", "priority", "0", "lookup", "local"
            )
            ip.assert_any_call(
                version, "rule", "del", "priority", "1", "ipproto", "udp", "prohibit"
            )
        udp.assert_called_once_with(False)


class LoopbackDelay(unittest.TestCase):
    def test_delay_requires_an_exact_supported_argument(self):
        argv = ["helper", "relay"]
        self.assertIsNone(experiment.arguments(argv).delay_ms)
        for value in ("30", "55", "75"):
            args = experiment.arguments(
                [*argv, "--voice", "--restore", "--delay-ms", value]
            )
            self.assertEqual(args.delay_ms, value)
        for bad in ("0", "030", "31", "75ms", "30 private"):
            error = io.StringIO()
            with redirect_stderr(error), self.assertRaises(SystemExit) as failure:
                experiment.arguments([*argv, "--delay-ms", bad])
            self.assertEqual(failure.exception.code, 2)
            self.assertNotIn("private", error.getvalue())

    def test_recheck_isolation_before_only_the_requested_netem_command(self):
        commands = Mock()
        with (
            patch.object(experiment.lab, "isolated", commands.isolated),
            patch.object(experiment.subprocess, "run", commands.run),
            redirect_stdout(io.StringIO()),
        ):
            with self.assertRaises(ValueError):
                experiment.delay_loopback("40")
            self.assertFalse(commands.mock_calls)
            commands.isolated.side_effect = ValueError
            with self.assertRaises(ValueError):
                experiment.delay_loopback("55")
            commands.run.assert_not_called()
            commands.isolated.side_effect = None
            commands.reset_mock()
            experiment.delay_loopback("55")
            null = experiment.subprocess.DEVNULL
            self.assertEqual(
                commands.mock_calls,
                [
                    call.isolated(),
                    call.run(
                        [
                            "tc",
                            "qdisc",
                            "add",
                            "dev",
                            "lo",
                            "root",
                            "netem",
                            "delay",
                            "55ms",
                        ],
                        env=experiment.lab.ENV,
                        check=True,
                        timeout=4,
                        stdin=null,
                        stdout=null,
                        stderr=null,
                    ),
                ],
            )
            commands.run.side_effect = FileNotFoundError("private path")
            with self.assertRaises(experiment.Failed) as failure:
                experiment.delay_loopback("75")
            self.assertNotIn("private", str(failure.exception))

    def test_delay_follows_direct_exchange_and_precedes_call(self):
        for delay in (None, "30"):
            steps = Mock()
            steps.call_start.side_effect = StopIteration
            with (
                patch.multiple(
                    experiment,
                    lab=Mock(),
                    peer=steps.peer,
                    continuous=steps.checked,
                    delay_loopback=steps.delay,
                    HeldCall=steps.call_start,
                ),
                redirect_stdout(io.StringIO()),
                self.assertRaises(StopIteration),
            ):
                experiment.exercise(None, None, None, False, True, delay)
            order = [item[0] for item in steps.mock_calls]
            expected = [
                "peer.request",
                "peer.accept",
                "peer.exchange",
                "peer.exchange",
                "peer.quiet",
                "checked",
            ]
            if delay is not None:
                expected.append("delay")
                steps.delay.assert_called_once_with(delay)
            self.assertEqual(order, expected + ["call_start"])


class HeldAudio(unittest.TestCase):
    def test_gap_count_excludes_loss_and_late_frames_from_recovery(self):
        stream = experiment.Audio(0)
        with patch.object(experiment, "monotonic") as clock:
            clock.return_value = 0.1
            stream.receive(0, stream.packet(0))
            stream.packet(1)
            late = stream.packet(1)
            clock.return_value = 1.1
            stream.receive(2, late)
            clock.return_value = 1.2
            stream.receive(3, stream.packet(2))
            self.assertEqual(stream.received, [1, 0, 1])
            self.assertEqual((stream.max_gap, stream.late), (2, 1))
            self.assertAlmostEqual(stream.max_interval, 1.1)
            with self.assertRaises(experiment.Failed):
                stream.sustained(2)
            for seq in range(4, 28):
                stream.receive(seq, stream.packet(2))
            stream.sustained(2)
            clock.return_value += 0.6
            with self.assertRaises(experiment.Failed):
                stream.sustained(2)

    def test_reject_crossed_or_replayed_audio(self):
        left, right = experiment.Audio(0), experiment.Audio(1)
        frame = left.packet(0)
        right.packet(0)
        with self.assertRaises(experiment.Failed):
            right.receive(0, frame)
        left.receive(0, frame)
        with self.assertRaises(experiment.Failed):
            left.receive(1, frame)
        with self.assertRaises(experiment.Failed):
            left.receive(0, left.packet(2))

    def test_early_end_only_reports_fixed_state_and_reason(self):
        held = experiment.HeldCall.__new__(experiment.HeldCall)
        held.phase = None
        held.peers = (endpoint("private", "direct"), endpoint("other", "relay"))
        for reason, expected in (("timeout", "timeout"), ("private", "unknown")):
            event = dict(type="voice", state="ended", reason=reason)
            with patch.object(
                experiment.peer,
                "raw_events",
                return_value=iter([(held.peers[0], event)]),
            ):
                with self.assertRaises(experiment.Failed) as ctx:
                    held.event(experiment.monotonic() + 1)
            self.assertIn("state=ended reason=" + expected, str(ctx.exception))
            self.assertNotIn("private", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
