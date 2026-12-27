# SPDX-License-Identifier: GPL-2.0-only
"""Synthetic USB registry, network and SSH fixtures. Never contact an adapter."""
import contextlib
import hashlib
import io
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import call, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import board
import mac_ncm


REGISTRY = """+-o Sample  <class IOUSBHostDevice, registered>
  | {
  |   "USB Product Name" = "akita RAM lab"
  |   "idVendor" = 7531
  |   "idProduct" = 260
  | }
  +-o CDC Network Control Model (NCM)@0  <class IOUSBHostInterface, registered>
  | +-o AppleUSBNCMControl  <class AppleUSBNCMControl, registered>
  |   +-o AppleUSBNCMData  <class AppleUSBNCMData, registered>
  |     +-o en9  <class IOEthernetInterface, registered>
  |       | {
  |       |   "BSD Name" = "en9"
  |       | }
"""
CONFIG = """en9: flags=8863<UP,BROADCAST,SMART,RUNNING,SIMPLEX,MULTICAST> mtu 1500
    inet 169.254.73.30 netmask 0xffff0000 broadcast 169.254.255.255
    status: active
"""
DIRECT = "169.254 link#12 UCSI en9 !\n"
ROUTES = ("default 192.0.2.1 UGSc en1\n169.254 link#7 UCS en1 !\n" + DIRECT
          + "169.254.73.30/32 link#12 UCS en9 !\n")
NEIGHBOR = "169.254.42.1 02:00:00:00:0:1 UHLSW en9 84\n"


class Registry(unittest.TestCase):
    def test_product_for_each_model(self):
        for device in board.PROFILES:
            mac_ncm.require_adapter(REGISTRY.replace("akita", device), device, "en9")

    def test_reject_wrong_product_driver_interface_and_ancestry(self):
        for bad in (
            "", REGISTRY * 2, REGISTRY.replace("akita", "husky"),
            REGISTRY.replace("7531", "1234"), REGISTRY.replace("260", "324"),
            REGISTRY.replace("class AppleUSBNCMData", "class OtherDriver"),
            REGISTRY.replace("class IOEthernetInterface", "class OtherInterface"),
            REGISTRY.replace('= "en9"', '= "en8"'), REGISTRY.replace("+-o en9", "+-o en7"),
            REGISTRY.replace("  |     +-o en9", "  |   +-o en9"),
            REGISTRY + '  |       |   "BSD Name" = "en9"\n',
            REGISTRY + "  |     +-o en8  <class IOEthernetInterface, registered>\n",
            REGISTRY.replace('  |   "idProduct" = 260', '') + '  |       |   "idProduct" = 260\n',
            REGISTRY.replace("  |     +-o en9", "+-o Other  <class IOUSBHostDevice, registered>\n  +-o en9"),
        ):
            with self.subTest(case=bad), self.assertRaises(ValueError):
                mac_ncm.require_adapter(bad, "akita", "en9")


class Routes(unittest.TestCase):
    def test_without_and_with_neighbor(self):
        for table in (DIRECT, ROUTES, ROUTES + NEIGHBOR, ROUTES + "169.254.42.1/32 link#12 UH en9\n",
                      DIRECT.replace("169.254 ", "169.254.0.0/16 "), DIRECT.replace("169.254 ", "169.254/16 ")):
            mac_ncm.require_routes(table, "en9", 12, board.REMOTE)

    def test_reject_missing_wrong_or_ambiguous_route(self):
        for table in (
            "", NEIGHBOR, ROUTES * 2, ROUTES.replace("UCSI", "UCS"), DIRECT.replace("link#12", "link#13"),
            DIRECT.replace("UCSI", "UR"), DIRECT.replace("UCSI", "UG"), DIRECT.replace("UCSI", "B"),
            DIRECT + "default 192.0.2.1 UGSc en9\n", DIRECT + "::/0 fe80::1%en9 UGSc en9\n",
            DIRECT + "169.254.42/24 link#12 UCSI en9", DIRECT + "169.254.invalid link#12 UCS en9",
            DIRECT + "169.254.42.1 192.0.2.1 UH en9", DIRECT + "169.254.42.1 link#9 UH en9",
            DIRECT + NEIGHBOR * 2, DIRECT + NEIGHBOR.replace("en9", "en7"),
            DIRECT + NEIGHBOR.replace("UHLSW", "UGH"), DIRECT + "169.254 link#9 UCSI en7",
        ):
            with self.subTest(table=table), self.assertRaises(ValueError):
                mac_ncm.require_routes(table, "en9", 12, board.REMOTE)


class MacNCM(unittest.TestCase):
    def setUp(self):
        self.enter_patch(patch.object(board.sys, "platform", "darwin"))
        self.output = self.enter_patch(patch.object(board, "output", side_effect=[CONFIG, REGISTRY, ROUTES]))
        self.index = self.enter_patch(patch.object(mac_ncm.socket, "if_nametoindex", return_value=12))
        self.socket = self.enter_patch(patch.object(mac_ncm.socket, "socket"))
        self.probe = self.socket.return_value.__enter__.return_value
        self.probe.getsockname.return_value = ("169.254.73.30", 12345)

    def enter_patch(self, item):
        self.addCleanup(item.stop)
        return item.start()

    @staticmethod
    def verify():
        return board.require_link("en9", mac_auto_link_local=True, mac_usb_ncm=True)

    def test_no_raw_route_socket_or_datagrams(self):
        self.assertEqual(self.verify(), "169.254.73.30")
        self.assertEqual(self.output.call_args_list, [
            call("/sbin/ifconfig", "-a"),
            call("/usr/sbin/ioreg", "-r", "-c", "IOUSBHostDevice", "-l", "-w", "0"),
            call("/usr/sbin/netstat", "-rn"),
        ])
        self.index.assert_called_once_with("en9")
        self.socket.assert_called_once_with(mac_ncm.socket.AF_INET, mac_ncm.socket.SOCK_DGRAM)
        self.assertEqual(self.probe.method_calls, [call.bind(("169.254.73.30", 0)),
                                                   call.connect((board.REMOTE, 2222)), call.getsockname()])

    def test_reject_inactive_wrong_source_or_extra_addresses(self):
        for bad in (CONFIG.replace("RUNNING", "DOWN"), CONFIG.replace("UP,", ""),
                    CONFIG.replace("active", "inactive"), CONFIG.replace("0xffff0000", "0xffffff00"),
                    CONFIG.replace("73.30", "42.1"), CONFIG + CONFIG.replace("en9", "en3"),
                    CONFIG + "    inet 192.0.2.1 netmask 0xffffff00\n"):
            self.output.side_effect = [bad, REGISTRY, ROUTES]
            with self.subTest(config=bad), self.assertRaises(ValueError):
                self.verify()
        self.socket.assert_not_called()

    def test_both_flags_required_on_mac_only(self):
        with patch.object(board, "verify_board") as verify, contextlib.redirect_stderr(io.StringIO()):
            args = ["board", "--mac-usb-ncm"]
            with self.assertRaises(SystemExit):
                board.main([*args, "--report", "en9"])
            args.append("--mac-auto-link-local")
            with self.assertRaises(SystemExit):
                board.main(args)
            with patch.object(board.sys, "platform", "linux"), self.assertRaises(SystemExit):
                board.main([*args, "--report", "en9"])
            verify.assert_not_called()
        self.output.assert_not_called()

    def test_wrong_udp_source_cannot_reach_ssh(self):
        self.probe.getsockname.return_value = ("192.0.2.1", 12345)
        with self.assertRaises(ValueError):
            self.verify()
        self.assertEqual(self.output.call_count, 3)

    def test_recheck_after_upload_and_before_seat(self):
        import seat
        info = {"host_pub": "ssh-ed25519 AAAA fixture", "release": "test-akita-lab", "root_size": 4,
                "root_sha256": hashlib.sha256(b"demo").hexdigest()}
        for upload, response in ((True, b"AKITA_ROOT_VERIFIED\n"), (False, b"AKITA_MANJARO test-akita-lab\n")):
            with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()), \
                    patch.object(seat, "prompt", return_value=b"fixture"), patch.object(subprocess, "run") as run:
                (Path(tmp) / "root.sqfs").write_bytes(b"demo")
                run.return_value = subprocess.CompletedProcess([], 0, response, b"")
                self.output.side_effect = [CONFIG, REGISTRY, ROUTES, CONFIG, REGISTRY.replace("akita", "husky")]
                with self.assertRaisesRegex(ValueError, "product mismatch"):
                    board.transfer(Path(tmp), info, "en9", upload, start_seat=not upload,
                                   mac_auto_link_local=True, mac_usb_ncm=True)
                run.assert_called_once()
                self.assertEqual(run.call_args.args[0][-1], "load-root" if upload else board.REPORT)

    def test_pinned_cli_rechecks_without_fallback(self):
        info = {"host_pub": "ssh-ed25519 AAAA fixture", "release": "test-akita-lab", "root_size": 4}
        ready = subprocess.CompletedProcess([], 0, b"AKITA_MANJARO test-akita-lab\n", b"")
        with tempfile.TemporaryDirectory() as tmp, patch.object(board, "verify_board", return_value=info), \
                patch.object(board.os, "umask"), patch.object(subprocess, "run", return_value=ready) as run, \
                contextlib.redirect_stdout(io.StringIO()):
            args = [tmp, "--mac-auto-link-local", "--mac-usb-ncm", "--report", "en9"]
            board.main(args)
            cmd = run.call_args.args[0]
            self.assertIn("StrictHostKeyChecking=yes", cmd)
            self.assertIn("HostKeyAlias=akita-private-board", cmd)
            self.assertEqual(cmd[cmd.index("-b") + 1], "169.254.73.30")
            self.output.side_effect = [CONFIG, REGISTRY, DIRECT.replace("link#12", "link#88")]
            with self.assertRaisesRegex(SystemExit, "interface index"):
                board.main(args)
            run.assert_called_once()
