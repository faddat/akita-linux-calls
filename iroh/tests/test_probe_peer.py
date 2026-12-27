# SPDX-License-Identifier: GPL-2.0-only
"""In-memory Opus and private pipe tests. No network route or audio device."""

import base64
from contextlib import contextmanager
import json
import os
from pathlib import Path
from select import select
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
VOICE = ROOT / "client/voice.py"
sys.path.insert(0, str(ROOT / "probe"))
import peer  # noqa: E402

OWN = "a" * 64
OTHER = "b" * 64
SAMPLE = bytes(peer.PCM_BYTES)


def message(**changes):
    cfg = dict(
        peer=OTHER,
        source="169.254.10.20",
        target="169.254.20.30",
        input=base64.b64encode(SAMPLE).decode("ascii"),
    )
    cfg.update(changes)
    return json.dumps(cfg).encode("ascii")


class BoundaryTests(unittest.TestCase):
    def test_direct_or_explicit_loopback(self):
        direct = peer.configuration(message(), OWN, True, False)
        self.assertEqual(
            direct, (OTHER, "169.254.10.20:7777", "169.254.20.30:7777", SAMPLE)
        )
        loop = message(source="127.0.0.1", target="127.0.0.1")
        a = peer.configuration(loop, OWN, True, True)
        b = peer.configuration(loop, OWN, False, True)
        self.assertEqual(a[1:3], ("127.0.0.1:17771", "127.0.0.1:17772"))
        self.assertEqual(a[1:3], b[2:0:-1])
        with self.assertRaises(peer.ProbeError):
            peer.configuration(loop, OWN, True, False)
        with self.assertRaises(peer.ProbeError):
            peer.configuration(message(), OWN, False, True)

    def test_rejects_non_local_routes_unknown_fields_and_bad_media(self):
        invalid = [
            {"source": "169.254.20.30"},
            {"source": "169.254.0.7"},
            {"target": "169.254.255.255"},
            {"source": "10.0.0.1"},
            {"target": "example.invalid"},
            {"target": "127.0.0.1"},
            {"target": "fe80::1"},
            {"source": 123},
            {"peer": OWN},
            {"peer": OTHER.upper()},
            {"peer": OTHER[:-1]},
            {"peer": None},
            {"input": "@!"},
            {"input": "AA=="},
            {"relay": True},
            {"input": base64.b64encode(SAMPLE + b"x").decode()},
        ]
        for i, changes in enumerate(invalid):
            with self.subTest(case=i), self.assertRaises((peer.ProbeError, ValueError)):
                peer.configuration(message(**changes), OWN, True, False)
        with self.assertRaises(peer.ProbeError):
            peer.record(b'{"peer":"a","peer":"b"}')
        with self.assertRaises(peer.ProbeError):
            peer.decode64("AB==")  # Noncanonical pad bits.

    def test_only_explicit_owned_regular_paths(self):
        with tempfile.TemporaryDirectory() as temp:
            helper = Path(temp) / "helper"
            helper.write_bytes(b"fixture")
            for mode in (0o600, 0o770, 0o707):
                helper.chmod(mode)
                with self.assertRaises(peer.ProbeError):
                    peer.trusted(helper, executable=True)
            helper.chmod(0o700)
            peer.trusted(helper, executable=True)
            # Some filesystems strip set-ID bits. Model the unsafe metadata.
            for unsafe in (0o4000, 0o2000):
                meta = Mock(
                    st_mode=helper.stat().st_mode | unsafe,
                    st_size=7,
                    st_uid=os.geteuid(),
                )
                with (
                    patch.object(Path, "lstat", return_value=meta),
                    self.assertRaises(peer.ProbeError),
                ):
                    peer.trusted(helper, executable=True)
            alias = Path(temp) / "alias"
            alias.symlink_to(helper)
            for path in (Path("helper"), alias, Path(temp)):
                with self.assertRaises(peer.ProbeError):
                    peer.trusted(path, executable=True)
            with self.assertRaises(peer.ProbeError):
                peer.trusted(helper)

    def test_bounded_pipe_timing_framing_and_booleans(self):
        parent, child = socket.socketpair(socket.AF_UNIX)
        with parent, child:
            link = peer.Channel(child, child)
            self.assertIsNone(link.line(0, optional=True))
            with self.assertRaises(TimeoutError):
                link.line(0)
            parent.sendall(b'{"type":"ready"}\n{"type":"connected","incoming":1}\n')
            link.expect("ready")
            with self.assertRaises(peer.ProbeError):
                link.expect("connected", incoming=True)
            parent.sendall(b"bad\n")
            with self.assertRaises(peer.ProbeError):
                link.line(peer.monotonic() + 1, limit=2)


class SimulatedLink:
    """Echo outbound packets while advancing a synthetic clock, losing frame 17."""

    def __init__(self):
        self.now = 0
        self.steps = []
        self.pending = None
        self.sent = 0

    def send(self, **message):
        if message["type"] == "audio":
            if self.sent != 17:
                self.pending = json.dumps(message).encode()
            self.sent += 1
        else:
            self.steps.append(("send", message))
            if message.get("data") == "ping":
                self.pending = json.dumps(message).encode()

    def expect(self, kind, **fields):
        self.steps.append(("expect", dict(type=kind, **fields)))

    def line(self, until, optional):
        if self.pending is None:
            self.now = until
            return None
        event, self.pending = self.pending, None
        return event


class ProbeMediaTests(unittest.TestCase):
    def setUp(self):
        self.voice = peer.codec(VOICE)
        self.voice._alsa = Mock(side_effect=AssertionError("ALSA forbidden"))
        self.voice._stream = Mock(side_effect=AssertionError("PCM devices forbidden"))
        self.voice.Voice = Mock(side_effect=AssertionError("capture forbidden"))

    def tearDown(self):
        self.voice._alsa.assert_not_called()
        self.voice._stream.assert_not_called()
        self.voice.Voice.assert_not_called()

    def test_both_roles_actual_opus_and_one_missing_frame(self):
        for dial in (True, False):
            link, host = SimulatedLink(), Mock()
            with patch.object(peer, "monotonic", lambda: link.now):
                peer.talk(link, host, self.voice, SAMPLE, dial)
            self.assertEqual(link.sent, 500)
            self.assertEqual(host.send.call_count, 2)
            active, closed = [call.kwargs for call in host.send.call_args_list]
            self.assertEqual(active, dict(phase="active", dial=dial))
            self.assertEqual(len(peer.decode64(closed.pop("pcm"))), 160000)
            self.assertEqual(
                closed,
                dict(
                    phase="closed",
                    dial=dial,
                    got=499,
                    count=500,
                    codec="opus",
                    peak_gap_ms=40.0,
                    seconds=9.98,
                ),
            )
            self.assertIn(
                ("expect", dict(type="connected", incoming=not dial)), link.steps
            )
            self.assertIn(
                ("send" if dial else "expect", dict(type="control", data="hangup")),
                link.steps,
            )
            self.assertEqual(link.steps[-1], ("expect", dict(type="disconnected")))

    def test_rejects_truncated_wrong_duration_duplicate_and_stray_events(self):
        rx = peer.Reception(self.voice)
        with self.voice._encoder() as encode:
            payload = encode(self.voice._Frame())

        def packet(number, data=payload, version=1):
            raw = self.voice._HEADER.pack(version, number) + data
            return dict(type="audio", data=base64.b64encode(raw).decode())

        rx.add(packet(4), 0.0)
        for bad in (
            packet(4),
            packet(500),
            packet(2, b""),
            packet(2, b"\x00"),
            packet(3, bytes(508)),
            packet(2, version=2),
            {"type": "disconnected"},
        ):
            with self.assertRaises(peer.ProbeError):
                rx.add(bad, 0.01)
        with self.assertRaises(peer.ProbeError):
            rx.result()


@unittest.skipIf(os.geteuid() == 0, "the endpoint rejects root")
class LifecycleTests(unittest.TestCase):
    @contextmanager
    def started(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            helper = folder / "helper"
            helper.write_text(
                "#!" + sys.executable + "\n"
                "from pathlib import Path\nimport sys\n"
                "if sys.argv[1] == 'keygen':\n"
                "    Path(sys.argv[3]).write_bytes(bytes(32))\n"
                "    print('a' * 64)\n"
                "else:\n"
                '    print(\'{\\"type\\":\\"ready\\"}\', flush=True)\n'
                "    sys.stdin.read()\n"
            )
            helper.chmod(0o700)
            command = [
                sys.executable,
                "-I",
                "-B",
                "-u",
                str(ROOT / "probe/peer.py"),
                "--helper",
                str(helper),
                "--voice",
                str(VOICE),
                "--first",
                "dial",
            ]
            with subprocess.Popen(
                command,
                env={**os.environ, "TMPDIR": tmp},
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            ) as proc:
                try:
                    self.assertTrue(select([proc.stdout], [], [], 5)[0])
                    self.assertEqual(
                        json.loads(proc.stdout.readline()),
                        dict(phase="public", identity=OWN),
                    )
                    yield proc, folder
                    self.assertEqual(list(folder.iterdir()), [helper])
                finally:
                    if proc.poll() is None:
                        proc.kill()

    def test_key_removed_by_ready_and_cleanup_on_bad_command(self):
        with self.started() as (proc, folder):
            proc.stdin.write(message() + b"\n")
            proc.stdin.flush()
            self.assertTrue(select([proc.stdout], [], [], 5)[0])
            self.assertEqual(json.loads(proc.stdout.readline()), dict(phase="ready"))
            self.assertFalse(list(folder.glob("**/identity")))
            out, err = proc.communicate(b"no\n", timeout=5)
            self.assertEqual(proc.returncode, 1)
            self.assertEqual(out, b"")
            self.assertEqual(err, b"akita-peer: expected_go\n")

    def test_termination_while_waiting_for_controller_cleans_up_key(self):
        with self.started() as (proc, folder):
            self.assertEqual(len(list(folder.glob("**/identity"))), 1)
            proc.terminate()
            self.assertEqual(proc.wait(timeout=5), 1)
            out, err = proc.communicate()
            self.assertEqual(out, b"")
            self.assertEqual(err, b"akita-peer: interrupted\n")


if __name__ == "__main__":
    unittest.main()
