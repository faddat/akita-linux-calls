# SPDX-License-Identifier: GPL-2.0-only
"""Offline HFP tests. No Bluetooth sockets, physical or virtual."""

import importlib.util
import math
from pathlib import Path
import struct
import sys
import threading
from types import SimpleNamespace
import unittest
from unittest import mock


PATH = Path(__file__).resolve().parents[1] / "headset-lab/headset.py"
SPEC = importlib.util.spec_from_file_location("headset", PATH)
headset = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(headset)
HF, AG = "02:00:00:00:00:01", "02:00:00:00:00:02"
REPLIES = (
    b"\r\n+BRS",
    b"F: 8\r\n\r\nO",
    b"K\r\n",
    b'\r\n+CIND: ("call",(0,1))\r\n\r\nOK\r\n',
    b"\r\n+CIND: 0\r\n\r\nOK\r\n",
    b"\r\nOK\r\n",
)


def endpoint():
    obj = mock.MagicMock()
    obj.__enter__.return_value = obj
    obj.getsockopt.return_value = struct.pack("=H", 72)
    return obj


class HeadsetTests(unittest.TestCase):
    def setUp(self):
        self.guard = mock.Mock(return_value=True)
        self.enterContext(
            mock.patch.dict(
                sys.modules,
                {
                    "lab_guard": SimpleNamespace(isolated_pair=self.guard),
                },
            )
        )
        self.listener, self.control = endpoint(), endpoint()
        self.control.recv.side_effect = REPLIES
        self.api = SimpleNamespace(
            AF_BLUETOOTH=31,
            SOCK_SEQPACKET=5,
            BTPROTO_SCO=2,
            SOCK_STREAM=1,
            BTPROTO_RFCOMM=3,
            socket=mock.Mock(side_effect=[self.listener, self.control]),
        )
        self.enterContext(mock.patch.object(headset, "socket", self.api))
        self.enterContext(mock.patch.object(headset, "select", self.select))
        self.enterContext(
            mock.patch.object(
                headset, "time", SimpleNamespace(monotonic=lambda: self.now)
            )
        )
        self.now = 1.0
        self.links = []
        self.idle = threading.Event()

    def select(self, reads, writes, errors, timeout):
        control, stream = reads
        if stream is self.listener:
            if not self.links:
                self.idle.set()
                threading.Event().wait(0.005)
                return [], [], []
            self.listener.accept.return_value = self.links.pop(0)
        else:
            self.now += timeout
        return [stream], [], []

    def test_guard_must_pass_before_socket_creation(self):
        self.guard.side_effect = ValueError
        with self.assertRaises(ValueError):
            with headset.Headset(HF, AG):
                self.fail()
        self.guard.assert_called_once_with(HF, AG)
        self.guard.side_effect = None
        for result in (None, False, 1):
            self.guard.return_value = result
            with self.assertRaises(RuntimeError):
                with headset.Headset(HF, AG):
                    self.fail()
        self.api.socket.assert_not_called()

    def test_control_setup_and_cleanup(self):
        with headset.Headset(HF, AG) as hf:
            self.guard.assert_called_once_with(HF, AG)
            self.assertEqual(
                self.api.socket.call_args_list,
                [mock.call(31, 5, 2), mock.call(31, 1, 3)],
            )
            self.listener.bind.assert_called_once_with(HF)
            self.listener.listen.assert_called_once_with(1)
            self.control.bind.assert_called_once_with((HF, 0))
            self.control.connect.assert_called_once_with((AG, 13))
            self.assertEqual(
                self.control.sendall.call_args_list,
                [
                    mock.call(b"AT+BRSF=0\r"),
                    mock.call(b"AT+CIND=?\r"),
                    mock.call(b"AT+CIND?\r"),
                    mock.call(b"AT+CMER=3,0,0,1,0\r"),
                ],
            )
            self.assertFalse(hf.connected)
            hf.check()
        self.listener.__exit__.assert_called_once()
        self.control.__exit__.assert_called_once()
        with self.assertRaises(OSError):
            hf.check()
        with self.assertRaises(RuntimeError):
            hf.__enter__()

    def test_rejected_setup_closes_both_channels(self):
        self.control.recv.side_effect = [b"\r\nERROR\r\n"]
        with self.assertRaises(OSError):
            with headset.Headset(HF, AG):
                self.fail()
        self.listener.__exit__.assert_called_once()
        self.control.__exit__.assert_called_once()

    def test_incomplete_or_oversized_response(self):
        for reply in [b"", b"x" * 1024, b"OK\r\n"]:
            with self.subTest(size=len(reply)), self.assertRaises(OSError):
                self.control.recv.side_effect = [reply]
                headset._handshake(self.control)

    def test_paced_tone_and_bounded_duplex_over_two_connections(self):
        first, second = endpoint(), endpoint()
        self.links = [(first, AG), (second, AG)]
        times = []
        sent = bytearray()
        hf = headset.Headset(HF, AG)

        def transmit(data):
            self.assertTrue(hf.connected)
            times.append(self.now)
            sent.extend(data)
            return len(data)

        first.send.side_effect = second.send.side_effect = transmit
        packets = [struct.pack("<h", i) * 36 for i in range(500)]
        first.recv.side_effect = [*packets[:400], b""]
        second.recv.side_effect = [
            *packets[400:],
            ConnectionResetError(headset.errno.ECONNRESET, "peer"),
        ]
        with hf:
            self.assertTrue(self.idle.wait(2))
            hf.check()
            self.assertFalse(hf.connected)
            self.assertEqual((hf.transmitted, hf.received), (18000, 18000))
            self.assertEqual(hf.take(), b"".join(packets)[-32000:])
            self.assertEqual(hf.take(), b"")
        for link in (first, second):
            link.__exit__.assert_called_once()
            link.getsockopt.assert_called_once_with(17, 1, 2)
        for i in range(400):
            self.assertAlmostEqual(times[i], 1 + i * 36 / 8000)
        samples = struct.unpack("<18000h", sent)
        expected = [
            8192 * math.sin(math.tau * 430 * i / 8000) for i in range(len(samples))
        ]
        self.assertLess(max(abs(a - b) for a, b in zip(samples, expected)), 0.51)

    def test_custom_playback_without_incoming_samples(self):
        link = endpoint()
        hf = headset.Headset(HF, AG, lambda n: b"\x01\x80" * n)
        hf._ready = mock.Mock(side_effect=[False, True])
        link.recv.return_value = b""
        link.send.return_value = 72
        hf._stream(self.control, link)
        link.send.assert_called_once_with(b"\x01\x80" * 36)
        self.assertEqual((hf.transmitted, hf.received), (36, 0))

    def test_invalid_mtu_packet_callback_and_short_write(self):
        for mtu, data, produce, written in (
            (0, b"ab", b"ab", 2),
            (3, b"ab", b"ab", 2),
            (256, b"ab", b"ab", 2),
            (2, b"x", b"ab", 2),
            (2, b"abcd", b"ab", 2),
            (2, b"ab", b"x", 2),
            (2, b"ab", b"ab", 1),
        ):
            hf = headset.Headset(HF, AG, lambda n: produce)
            link = endpoint()
            link.getsockopt.return_value = struct.pack("=H", mtu)
            link.recv.side_effect = [data, b""]
            link.send.return_value = written
            with self.subTest(mtu=mtu, data=data, produce=produce, written=written):
                with self.assertRaises((ValueError, OSError)):
                    hf._stream(self.control, link)
                self.assertEqual(hf.transmitted, 0)

    def test_wrong_peer_stops_worker_without_sending(self):
        link = endpoint()
        self.links = [(link, HF)]
        with self.assertRaisesRegex(OSError, "headset failed"):
            with headset.Headset(HF, AG) as hf:
                self.assertTrue(hf._failed.wait(1))
                with self.assertRaisesRegex(OSError, "unavailable"):
                    hf.check()
        link.__exit__.assert_called_once()
        link.send.assert_not_called()

    def test_control_disconnect_is_fatal_even_while_waiting_for_sco(self):
        self.control.recv.side_effect = [*REPLIES, b""]
        with mock.patch.object(
            headset, "select", return_value=([self.control], [], [])
        ):
            with self.assertRaisesRegex(OSError, "headset failed"):
                with headset.Headset(HF, AG) as hf:
                    self.assertTrue(hf._failed.wait(1))
        self.listener.accept.assert_not_called()
        self.assertFalse(hf.connected)


if __name__ == "__main__":
    unittest.main()
