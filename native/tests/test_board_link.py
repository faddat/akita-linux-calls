# SPDX-License-Identifier: GPL-2.0-only
"""Host-side USB policy tests. These never inspect a real interface."""
import contextlib
import io
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import board


class HostRoutes(unittest.TestCase):
    def test_mac(self):
        config = ("en17: flags=8863<UP,BROADCAST,SMART,RUNNING,SIMPLEX,MULTICAST> mtu 1500\n"
                  "\tinet 169.254.42.2 netmask 0xffff0000 broadcast 169.254.255.255\n")
        route = "   route to: 169.254.42.1\n  interface: en17\n      flags: <UP,HOST,DONE,LLINFO>\n"
        self.assertTrue(board.mac_link("en17", config, route, "default 10.1.2.3 UGSc en0\n"))
        self.assertFalse(board.mac_link("en17", config, route, "default 10.1.2.3 UGSc en17\n"))
        self.assertFalse(board.mac_link("en17", config, route.replace("HOST", "GATEWAY"), ""))
        self.assertFalse(board.mac_link("en17", config, route.replace("en17", "en7"), ""))
        self.assertFalse(board.mac_link("en17", config + "\tinet 192.168.0.1 netmask 0xffffff00\n", route, ""))
        self.assertFalse(board.mac_link("en17", config.replace(".42.2", ".42.3"), route, ""))

    def test_linux(self):
        addr = [{"ifname": "usb1", "flags": ["UP"], "addr_info": [
            {"family": "inet", "local": board.LOCAL, "prefixlen": 16}]}]
        route = {"dev": "usb1", "from": board.LOCAL, "dst": board.REMOTE}
        self.assertTrue(board.linux_link("usb1", addr, [route], [], "cdc_ncm"))
        for mismatch in ({"gateway": "10.0.0.1"}, {"via": "10.0.0.1"}, {"dev": "eno1"}, {"from": "127.0.0.1"}):
            self.assertFalse(board.linux_link("usb1", addr, [route | mismatch], [], "cdc_ncm"))
        self.assertFalse(board.linux_link("usb1", addr, [route], [{"default": "x"}], "cdc_ncm"))
        self.assertFalse(board.linux_link("usb1", addr, [route], [], "virtio_net"))
        self.assertFalse(board.linux_link("usb1", addr, [], [], "cdc_ncm"))

    def test_names(self):
        with patch.object(board, "output", side_effect=AssertionError()):
            for name in ("-e", "usb/2", "a b", "en1\n", "", "../usb0"):
                with self.assertRaises(ValueError):
                    board.require_link(name)

    def test_ssh_configuration(self):
        for load in (True, False):
            command = board.ssh_args(Path("/tmp/private folder/known_hosts"), load)
            self.assertEqual(command[command.index("-b") + 1], board.LOCAL)
            self.assertEqual(command[command.index("-p") + 1], "2222" if load else "2223")
            self.assertIn("IdentityAgent=none", command)
            self.assertIn("StrictHostKeyChecking=yes", command)
            self.assertIn("ClearAllForwardings=yes", command)
            self.assertEqual(command[-2:], [f"root@{board.REMOTE}", "load-root" if load else board.REPORT])
        with self.assertRaises(ValueError):
            board.ssh_args(Path("/tmp/%h/key"), True)


class Transfer(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        (self.path / "root.sqfs").write_bytes(b"demo")
        self.info = {"root_size": 4, "host_pub": "ssh-ed25519 AAAA fake", "release": "test-lab"}
        self.ack = subprocess.CompletedProcess([], 0, b"AKITA_ROOT_VERIFIED\n", b"")
        self.ready = subprocess.CompletedProcess([], 0, b"AKITA_MANJARO test-lab\n", b"")
        self.retry = subprocess.CompletedProcess([], 255, b"", b"connection refused")
        self.run = self.start_patch(patch.object(board.subprocess, "run"))
        self.link = self.start_patch(patch.object(board, "require_link"))
        self.start_patch(patch.object(board.time, "sleep"))

    def start_patch(self, item):
        self.addCleanup(item.stop)
        return item.start()

    def invoke(self, load=True):
        with contextlib.redirect_stdout(io.StringIO()):
            board.transfer(self.path, self.info, "usb1", load)

    def test_success_retries_report_only(self):
        self.run.side_effect = [self.ack, self.retry, self.ready]
        self.invoke()
        self.assertEqual(self.link.call_count, 3)
        self.assertEqual([c.args[0][-1] for c in self.run.call_args_list],
                         ["load-root", board.REPORT, board.REPORT])

    def test_report_only(self):
        self.run.return_value = self.ready
        self.invoke(False)
        self.assertEqual(self.run.call_count, 1)
        self.assertEqual(self.run.call_args.args[0][-1], board.REPORT)
        self.assertEqual(self.run.call_args.kwargs["input"], b"")

    def test_bad_ack(self):
        self.run.return_value = subprocess.CompletedProcess([], 0, b"wrong\n", b"")
        with self.assertRaises(RuntimeError):
            self.invoke()
        self.assertEqual(self.run.call_count, 1)

    def test_bad_release_or_host(self):
        for bad in (subprocess.CompletedProcess([], 0, b"AKITA_MANJARO other\n", b""),
                    subprocess.CompletedProcess([], 255, b"", b"host key verification failed")):
            self.run.side_effect = [self.ack, bad]
            with self.assertRaises(RuntimeError):
                self.invoke()

    def test_mismatched_root(self):
        self.info["root_size"] = 5
        with self.assertRaises(ValueError):
            self.invoke()
        self.run.assert_not_called()

    def test_misrouted(self):
        self.link.side_effect = ValueError("wrong route")
        with self.assertRaises(ValueError):
            self.invoke()
        self.run.assert_not_called()
