# SPDX-License-Identifier: GPL-2.0-only
"""Synthetic H4 streams only. No sockets, terminals, daemons or HCI devices."""

import importlib.util
import os
from pathlib import Path
import stat
import threading
from types import SimpleNamespace
import unittest
from unittest import mock


spec = importlib.util.spec_from_file_location(
    "controllers", Path(__file__).resolve().parents[1] / "headset-lab/controllers.py"
)
h4 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(h4)

COMMAND = b"\x01\x03\x0c\x00"
EVENT = b"\x04\x0e\x04\x01\x03\x0c\x00"
ACL = b"\x02\x01\x00\x00\x01" + bytes(range(256))
SCO = b"\x03\x02\x00\x30" + bytes(range(48))
SERVER = "/private/bt-server-bredrle"


class Framing(unittest.TestCase):
    def test_every_split_and_coalesced_packets(self):
        for kinds, packet in (
            (h4._TX, COMMAND),
            (h4._TX, ACL),
            (h4._TX, SCO),
            (h4._RX, EVENT),
            (h4._RX, ACL),
            (h4._RX, SCO),
        ):
            for end in range(len(packet)):
                self.assertEqual(h4._packet_size(packet[:end], kinds), 0)
            self.assertEqual(h4._packet_size(packet + SCO, kinds), len(packet))

    def test_wrong_direction_and_bad_size(self):
        for kinds, packet in (
            (h4._TX, EVENT),
            (h4._RX, COMMAND),
            (h4._TX, b"\x05"),
            (h4._RX, b"\x00"),
            (h4._TX, b"\x02\x01\x00\xff\xff"),
        ):
            with self.assertRaises(ValueError):
                h4._packet_size(packet, kinds)

    def test_backpressure_partial_write_and_stall(self):
        counts = {"tx_sco": 0}
        flow = h4._Flow(11, 31, h4._TX, counts)
        lock = threading.Lock()
        with mock.patch.object(h4, "os") as io:
            io.read.return_value = SCO + SCO
            flow.read()
            io.read.assert_called_once_with(11, h4._LIMIT)
            io.write.side_effect = [3, len(SCO) - 3, len(SCO)]
            flow.write(lock)
            self.assertEqual(counts["tx_sco"], 0)
            reads, writes = [], []
            flow.interests(reads, writes, flow.deadline - 1)
            self.assertEqual((reads, writes), ([], [31]))
            with self.assertRaises(TimeoutError):
                flow.interests([], [], flow.deadline)
            flow.write(lock)
            flow.write(lock)
            self.assertEqual(counts["tx_sco"], 2)
            self.assertEqual(
                io.write.call_args_list,
                [mock.call(31, SCO), mock.call(31, SCO[3:]), mock.call(31, SCO)],
            )
            self.assertIsNone(flow.deadline)
            io.read.return_value = ACL[:2]
            flow.read()
            io.read.return_value = b""
            with self.assertRaises(EOFError):
                flow.read()
            io.read.assert_called_with(11, h4._LIMIT - 2)

    def test_private_socket_only(self):
        path = mock.Mock(name="server")
        path.name = "bt-server-bredrle"
        path.resolve.return_value = path
        parent = SimpleNamespace(st_mode=stat.S_IFDIR | 0o700, st_uid=9)
        info = SimpleNamespace(
            st_mode=stat.S_IFSOCK, st_uid=9, st_nlink=1, st_dev=2, st_ino=3
        )
        path.parent.lstat.return_value = parent
        path.lstat.return_value = info
        with mock.patch.object(h4, "os") as io:
            io.geteuid.return_value = 9
            self.assertEqual(h4._private_server(path), (2, 3))
            for obj, attr, bad in (
                (parent, "st_mode", stat.S_IFDIR | 0o755),
                (parent, "st_uid", 10),
                (info, "st_uid", 10),
                (info, "st_mode", stat.S_IFREG),
                (info, "st_nlink", 2),
                (path.resolve, "return_value", object()),
            ):
                with mock.patch.object(obj, attr, bad), self.assertRaises(ValueError):
                    h4._private_server(path)
            for bad in ("bt-server-bredrle", "/private/wrong"):
                with self.assertRaises(ValueError):
                    h4._private_server(Path(bad))


class Bridge(unittest.TestCase):
    def setUp(self):
        self.io = mock.Mock(fspath=os.fspath)
        self.io.openpty.side_effect = [(11, 12), (21, 22)]
        self.io.ttyname.side_effect = ["/dev/pts/1", "/dev/pts/2"]
        self.term = mock.Mock(B3000000=3000000, CREAD=1, CLOCAL=2, CRTSCTS=4, TCSANOW=0)
        self.term.tcgetattr.side_effect = lambda fd: [0, 0, 4, 0, 0, 0, []]
        self.streams = [mock.MagicMock(), mock.MagicMock()]
        for stream, fd in zip(self.streams, (31, 32)):
            stream.__enter__.return_value = stream
            stream.fileno.return_value = fd
        self.net = mock.Mock(AF_UNIX=1, SOCK_STREAM=2)
        self.net.socket.side_effect = self.streams
        self.path = mock.Mock(return_value=(2, 3))
        self.incoming = {11: [], 21: [], 31: [], 32: []}
        self.idle = threading.Event()
        self.enterContext(
            mock.patch.multiple(
                h4,
                os=self.io,
                termios=self.term,
                tty=mock.Mock(),
                socket=self.net,
                _private_server=self.path,
                select=self.poll,
            )
        )
        self.bridge = h4.Controllers(SERVER)
        self.net.socket.assert_not_called()
        self.io.openpty.assert_not_called()

    def poll(self, reads, writes, errors, timeout):
        ready = [fd for fd in reads if self.incoming[fd]]
        if not ready and not writes:
            self.idle.set()
            threading.Event().wait(0.005)
        return ready, writes, []

    def test_two_independent_duplex_streams(self):
        self.incoming = {
            11: [COMMAND[:2], COMMAND[2:] + ACL + SCO],
            21: [SCO + SCO],
            31: [EVENT + SCO],
            32: [ACL[:3], ACL[3:] + SCO + SCO],
        }
        output = {fd: bytearray() for fd in self.incoming}
        retry = {11, 32}

        def write(fd, data):
            if fd in retry:
                retry.remove(fd)
                raise BlockingIOError
            output[fd].extend(data)
            return len(data)

        self.io.read.side_effect = lambda fd, limit: self.incoming[fd].pop(0)
        self.io.write.side_effect = write
        with self.bridge as links:
            self.assertEqual(links.slaves, ("/dev/pts/1", "/dev/pts/2"))
            self.assertTrue(self.idle.wait(2))
            links.check()
            self.assertEqual(output[11], EVENT + SCO)
            self.assertEqual(output[21], ACL + SCO + SCO)
            self.assertEqual(output[31], COMMAND + ACL + SCO)
            self.assertEqual(output[32], SCO + SCO)
            self.assertEqual(
                links.stats(),
                (
                    dict(tx_cmd=1, tx_acl=1, tx_sco=1, rx_event=1, rx_acl=0, rx_sco=1),
                    dict(tx_cmd=0, tx_acl=0, tx_sco=2, rx_event=0, rx_acl=1, rx_sco=2),
                ),
            )
            links.stats()[0]["tx_cmd"] = 42
            self.io.close.assert_not_called()
        self.assertEqual(links.stats()[0]["tx_cmd"], 1)
        self.assertEqual(links.slaves, ())
        self.assertEqual(h4.tty.cfmakeraw.call_count, 2)
        for call, fd in zip(self.term.tcsetattr.call_args_list, (12, 22), strict=True):
            self.assertEqual(call.args, (fd, 0, [0, 0, 3, 0, 3000000, 3000000, []]))
        for stream in self.streams:
            stream.connect.assert_called_once_with(SERVER)
            stream.setblocking.assert_called_once_with(False)
            stream.__exit__.assert_called_once()
        self.assertCountEqual(
            [c.args[0] for c in self.io.close.call_args_list], [11, 12, 21, 22]
        )

    def test_worker_error_reported_and_resources_closed(self):
        self.incoming[31] = [b"bad"]
        self.io.read.return_value = b"\xff"
        with self.assertRaisesRegex(RuntimeError, "H4 transport failed"):
            with self.bridge as links:
                self.assertTrue(links._failed.wait(2))
                with self.assertRaisesRegex(RuntimeError, "H4 transport unavailable"):
                    links.check()
        self.io.write.assert_not_called()
        self.assertEqual(self.io.close.call_count, 4)

    def test_failed_second_connect_cleans_first_pair(self):
        self.streams[1].connect.side_effect = ConnectionRefusedError
        with self.assertRaises(ConnectionRefusedError):
            self.bridge.__enter__()
        self.assertEqual(self.io.close.call_args_list, [mock.call(12), mock.call(11)])
        for stream in self.streams:
            stream.__exit__.assert_called_once()

    def test_replaced_server_prevents_start(self):
        self.path.side_effect = [(2, 3), (2, 4)]
        with self.assertRaisesRegex(RuntimeError, "server changed"):
            self.bridge.__enter__()
        self.assertEqual(self.io.close.call_count, 4)
        self.io.read.assert_not_called()


if __name__ == "__main__":
    unittest.main()
