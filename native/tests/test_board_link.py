# SPDX-License-Identifier: GPL-2.0-only
"""Host-side USB policy tests. These never inspect a real interface."""
import contextlib
import hashlib
import io
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import board


@patch.object(board.sys, "platform", "darwin")
class MacAutoLink(unittest.TestCase):
    config = ("en17: flags=8863<UP,BROADCAST,SMART,RUNNING,SIMPLEX,MULTICAST> mtu 1500\n"
              "\tinet 169.254.83.207 netmask 0xffff0000 broadcast 169.254.255.255\n"
              "\tstatus: active\n")
    route = ("   route to: 169.254.42.1\ndestination: 169.254.0.0\n       mask: 255.255.0.0\n"
             "  interface: en17\n      flags: <UP,DONE,CLONING,IFSCOPE>\n")

    def test_scoped_read_only_lookup_and_static_default(self):
        with patch.object(board, "output") as output:
            output.side_effect = [self.config]
            with self.assertRaises(ValueError):
                board.require_link("en17")
            for source in ("169.254.83.207", "169.254.1.0", "169.254.254.255"):
                output.reset_mock()
                output.side_effect = [self.config.replace("169.254.83.207", source), self.route,
                                      "default 192.0.2.1 UGSc en0\n"]
                self.assertEqual(board.require_link("en17", mac_auto_link_local=True), source)
                self.assertEqual([call.args for call in output.call_args_list], [
                    ("ifconfig", "-a"), ("route", "-n", "get", "-ifscope", "en17", "169.254.42.1"),
                    ("netstat", "-rn"),
                ])

    def test_reject_reserved_addresses_peer_and_competing_links(self):
        with patch.object(board, "output") as output:
            for address in ("169.254.0.8", "169.254.255.4", "169.254.42.1", "169.254.44.1",
                            "169.254.2.256", "169.254.03.3", "192.0.2.7"):
                output.side_effect = [self.config.replace("169.254.83.207", address)]
                with self.subTest(address=address), self.assertRaises(ValueError):
                    board.require_link("en17", mac_auto_link_local=True)
            output.side_effect = [self.config + self.config.replace("en17", "en18")]
            with self.assertRaises(ValueError):
                board.require_link("en17", mac_auto_link_local=True)

    def test_reject_bad_link_or_route(self):
        with patch.object(board, "output") as output:
            for config in (self.config.replace("UP,", ""), self.config.replace("active", "inactive"),
                           self.config.replace("0xffff0000", "0xffffff00"),
                           self.config + "\tinet 192.0.2.10 netmask 0xffffff00\n"):
                output.side_effect = [config, self.route, ""]
                with self.assertRaises(ValueError):
                    board.require_link("en17", mac_auto_link_local=True)
            for route in (self.route.replace("en17", "en18"), self.route.replace("42.1", "42.1%en18"),
                          self.route.replace("UP", "GATEWAY,UP"), self.route + "    gateway: 192.0.2.1\n",
                          self.route.replace("UP", "REJECT"), self.route.replace("UP", "UP,BLACKHOLE")):
                output.side_effect = [self.config, route, ""]
                with self.assertRaises(ValueError):
                    board.require_link("en17", mac_auto_link_local=True)
            for route in ("default 192.0.2.1 UGSc en17", "::/0 fe80::1%en17 UGcIg en17"):
                output.side_effect = [self.config, self.route, route]
                with self.assertRaises(ValueError):
                    board.require_link("en17", mac_auto_link_local=True)

    def test_flag_requires_mac_and_operation(self):
        with patch.object(board, "verify_board") as verify, contextlib.redirect_stderr(io.StringIO()):
            args = ["board", "--mac-auto-link-local"]
            with self.assertRaises(SystemExit):
                board.main(args)
            with patch.object(board.sys, "platform", "linux"):
                with self.assertRaises(SystemExit):
                    board.main(args + ["--report", "en17"])
                with self.assertRaises(ValueError):
                    board.require_link("en17", mac_auto_link_local=True)
            verify.assert_not_called()

    def test_all_ssh_stages_use_checked_source_and_pinned_identity(self):
        import seat
        info = {"root_size": 4, "host_pub": "ssh-ed25519 AAAA fake", "release": "test-akita-lab",
                "root_sha256": hashlib.sha256(b"demo").hexdigest()}
        ready = subprocess.CompletedProcess([], 0, b"AKITA_MANJARO test-akita-lab\n", b"")
        with tempfile.TemporaryDirectory() as tmp, patch.object(board, "output") as output, \
                patch.object(board, "verify_board", return_value=info), patch.object(board.os, "umask"), \
                patch.object(board.subprocess, "run") as run, patch.object(seat, "prompt", return_value=b"fixture"), \
                contextlib.redirect_stdout(io.StringIO()):
            (Path(tmp) / "root.sqfs").write_bytes(b"demo")
            output.side_effect = [self.config, self.route, ""] * 4
            run.side_effect = [subprocess.CompletedProcess([], 0, b"AKITA_ROOT_VERIFIED\n", b""), ready, ready,
                               subprocess.CompletedProcess([], 0, b"AKITA_PHOSH_STARTED\n", b"")]
            for action in ("--load-root", "--start-seat"):
                board.main([tmp, "--mac-auto-link-local", action, "en17"])
            self.assertEqual(output.call_count, 12)
            self.assertEqual([call.args[0][-1] for call in run.call_args_list],
                             ["load-root", board.REPORT, board.REPORT, seat.AKITA])
            for call in run.call_args_list:
                args = call.args[0]
                self.assertEqual(args[args.index("-b") + 1], "169.254.83.207")
                self.assertEqual(args[-2], "root@169.254.42.1")
                self.assertIn("StrictHostKeyChecking=yes", args)
                self.assertIn("HostKeyAlias=akita-private-board", args)
                self.assertIn("IdentitiesOnly=yes", args)


class HostRoutes(unittest.TestCase):
    def test_husky_addresses_are_exclusive_on_both_hosts(self):
        config = "en5: flags=1<UP>\n\tinet 169.254.44.2 netmask 0xffff0000\n"
        mac = "route to: 169.254.44.1\ninterface: en5\nflags: <UP,HOST>\n"
        addr = {"ifname": "usb1", "flags": ["UP"], "addr_info": [
            {"family": "inet", "local": "169.254.44.2", "prefixlen": 16}]}
        route = {"dev": "usb1", "from": "169.254.44.2", "dst": "169.254.44.1"}
        for model in ("akita", "komodo", "husky"):
            self.assertEqual(board.mac_link("en5", config, mac, "", model), model == "husky")
            self.assertEqual(board.linux_link("usb1", [addr], [route], [], "cdc_ncm", model), model == "husky")
        for local in ("169.254.42.2", "169.254.43.2"):
            other = {"ifname": "usb0", "addr_info": [{"family": "inet", "local": local, "prefixlen": 16}]}
            self.assertFalse(board.linux_link("usb1", [addr, other], [route], [], "cdc_ncm", "husky"))
            with patch.object(board.sys, "platform", "darwin"), patch.object(board, "output") as output:
                output.return_value = config + config.replace("en5", "en6").replace("169.254.44.2", local)
                with self.assertRaises(ValueError):
                    board.require_link("en5", "husky")

    def test_reports_guard_against_all_other_profiles(self):
        for model, expected in board.PROFILES.items():
            report = board.report_for(model)
            self.assertIn(f'grep -Fxq {expected.compatible}\n', report)
            rejected = report.split("for other in ")[1].split("; do")[0].split()
            self.assertCountEqual(rejected, [p.compatible for name, p in board.PROFILES.items() if name != model])
            self.assertIn('grep -Fxq "$other"; then exit 69', report)

    def test_komodo_mac_requires_unique_host_and_correct_target(self):
        config = ("en17: flags=8863<UP,BROADCAST,RUNNING> mtu 1500\n"
                  "\tinet 169.254.43.2 netmask 0xffff0000 broadcast 169.254.255.255\n")
        route = "   route to: 169.254.43.1\n  interface: en17\n      flags: <UP,HOST,DONE,LLINFO>\n"
        self.assertTrue(board.mac_link("en17", config, route, "", "komodo"))
        self.assertFalse(board.mac_link("en17", config, route, ""))
        for wrong in (route.replace(".43.1", ".42.1"), route + "  interface: en17\n"):
            self.assertFalse(board.mac_link("en17", config, wrong, "", "komodo"))
        with patch.object(board.sys, "platform", "darwin"), patch.object(board, "output") as output:
            output.side_effect = [config, route, ""]
            board.require_link("en17", "komodo")
            self.assertEqual(output.call_args_list[1].args, ("route", "-n", "get", "169.254.43.1"))
            for alias in ("169.254.42.2", "169.254.43.2", "169.254.43.1"):
                extra = config.replace("en17", "en18").replace("169.254.43.2", alias)
                output.side_effect = [config + extra]
                with self.assertRaises(ValueError):
                    board.require_link("en17", "komodo")

    def test_komodo_linux_rejects_wrong_source_and_competing_prefix(self):
        addr = {"ifname": "usb1", "flags": ["UP"], "addr_info": [
            {"family": "inet", "local": "169.254.43.2", "prefixlen": 16}]}
        route = {"dev": "usb1", "from": "169.254.43.2", "dst": "169.254.43.1"}
        self.assertTrue(board.linux_link("usb1", [addr], [route], [], "cdc_ncm", "komodo"))
        self.assertFalse(board.linux_link("usb1", [addr], [route], [], "cdc_ncm"))
        for mismatch in ({"from": board.LOCAL}, {"dst": board.REMOTE}, {"prefsrc": board.LOCAL}):
            self.assertFalse(board.linux_link("usb1", [addr], [route | mismatch], [], "cdc_ncm", "komodo"))
        other = {"ifname": "usb0", "addr_info": [{"family": "inet", "local": board.LOCAL, "prefixlen": 16}]}
        self.assertFalse(board.linux_link("usb1", [addr, other], [route], [], "cdc_ncm", "komodo"))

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
        self.info = {"root_size": 4, "host_pub": "ssh-ed25519 AAAA fake", "release": "test-akita-lab",
                     "root_sha256": hashlib.sha256(b"demo").hexdigest()}
        self.ack = subprocess.CompletedProcess([], 0, b"AKITA_ROOT_VERIFIED\n", b"")
        self.ready = subprocess.CompletedProcess([], 0, b"AKITA_MANJARO test-akita-lab\n", b"")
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

    def test_same_length_changed_root(self):
        (self.path / "root.sqfs").write_bytes(b"oops")
        with self.assertRaisesRegex(ValueError, "Root changed"):
            self.invoke()
        self.run.assert_not_called()

    def test_komodo_pins_both_servers_and_checks_identity(self):
        info = self.info | {"release": "7-komodo-ram-stage1-test"}

        def reply(command, **kwargs):
            self.assertIn("HostKeyAlias=komodo-private-board", command)
            self.assertIn("StrictHostKeyChecking=yes", command)
            self.assertIn("IdentitiesOnly=yes", command)
            self.assertEqual(command[command.index("-b") + 1], "169.254.43.2")
            self.assertEqual(command[-2], "root@169.254.43.1")
            hosts = next(v for v in command if v.startswith("UserKnownHostsFile=")).split('"')[1]
            self.assertEqual(Path(hosts).read_text(), "komodo-private-board ssh-ed25519 AAAA\n")
            if command[-1] == "load-root":
                self.assertEqual(command[command.index("-p") + 1], "2222")
                self.assertEqual(kwargs["stdin"].read(), b"demo")
                return self.ack
            self.assertEqual(command[command.index("-p") + 1], "2223")
            self.assertIn("= 'komodo usb0 169.254.43.1'", command[-1])
            self.assertIn("grep -Fxq google,zumapro-komodo", command[-1])
            self.assertIn("169.254.43.1/16", command[-1])
            self.assertEqual(kwargs["input"], b"")
            return subprocess.CompletedProcess([], 0, b"KOMODO_MANJARO 7-komodo-ram-stage1-test\n", b"")

        self.run.side_effect = reply
        with contextlib.redirect_stdout(io.StringIO()):
            board.transfer(self.path, info, "usb1", True, device="komodo")
        self.assertEqual(self.run.call_count, 2)
        self.assertEqual([call.args for call in self.link.call_args_list], [("usb1", "komodo")] * 2)

    def test_komodo_refuses_mixed_profiles_and_seat_before_ssh(self):
        komodo = self.info | {"release": "7-komodo-ram-stage1-test"}
        for device, info in (("akita", komodo), ("komodo", self.info)):
            with self.assertRaises(ValueError):
                board.transfer(self.path, info, "usb1", True, device=device)
        with self.assertRaisesRegex(ValueError, "only on Akita"):
            board.transfer(self.path, komodo, "usb1", False, start_seat=True, device="komodo")
        self.run.assert_not_called()
        self.link.assert_not_called()

    def test_husky_server_identity_and_report(self):
        info = self.info | {"release": "7.3.0-rc6-husky-ram-03014b76"}
        ready = subprocess.CompletedProcess([], 0, b"HUSKY_MANJARO 7.3.0-rc6-husky-ram-03014b76\n", b"")
        self.run.side_effect = [self.ack, ready]
        with contextlib.redirect_stdout(io.StringIO()):
            board.transfer(self.path, info, "usb1", True, device="husky")
        self.assertEqual([call.args for call in self.link.call_args_list], [("usb1", "husky")] * 2)
        upload, report = (call.args[0] for call in self.run.call_args_list)
        for cmd, port in ((upload, "2222"), (report, "2223")):
            self.assertIn("HostKeyAlias=husky-private-board", cmd)
            self.assertIn("StrictHostKeyChecking=yes", cmd)
            self.assertEqual(cmd[cmd.index("-b") + 1], "169.254.44.2")
            self.assertEqual(cmd[cmd.index("-p") + 1], port)
            self.assertEqual(cmd[-2], "root@169.254.44.1")
        self.assertEqual(upload[-1], "load-root")
        self.assertIn("= 'husky usb0 169.254.44.1'", report[-1])
        self.assertIn("grep -Fxq google,zuma-husky", report[-1])
        self.assertIn("169.254.44.1/16", report[-1])
        self.run.side_effect = [subprocess.CompletedProcess([], 0, ready.stdout.replace(b"HUSKY", b"AKITA"), b"")]
        with self.assertRaisesRegex(RuntimeError, "Unexpected system"):
            board.transfer(self.path, info, "usb1", False, device="husky")

    def test_husky_rejects_crossed_and_ambiguous_releases_and_seat(self):
        husky = self.info | {"release": "7-husky-ram-test"}
        mixed = self.info | {"release": "7-komodo-ram-husky-ram-test"}
        for other, info in (("akita", self.info), ("komodo", self.info | {"release": "7-komodo-ram-test"})):
            with self.assertRaises(ValueError):
                board.transfer(self.path, husky, "usb1", True, device=other)
            with self.assertRaises(ValueError):
                board.transfer(self.path, info, "usb1", True, device="husky")
        for model in board.PROFILES:
            with self.assertRaises(ValueError):
                board.transfer(self.path, mixed, "usb1", True, device=model)
        with self.assertRaisesRegex(ValueError, "only on Akita"):
            board.transfer(self.path, husky, "usb1", False, device="husky", start_seat=True)
        self.link.assert_not_called()
        self.run.assert_not_called()

    def test_cli_checks_each_board_for_each_operation(self):
        with patch.object(board, "verify_board", return_value=self.info) as verify, \
                patch.object(board, "transfer") as transfer, patch.object(board.os, "umask"), \
                contextlib.redirect_stdout(io.StringIO()):
            board.main([str(self.path)])
            verify.assert_called_once_with(self.path, device="akita")
            for model in ("komodo", "husky"):
                board.main([str(self.path), "--device", model])
                verify.assert_called_with(self.path, device=model)
            transfer.assert_not_called()
            for model in ("komodo", "husky"):
                for flag in ("--load-root", "--report"):
                    board.main([str(self.path), "--device", model, flag, "usb1"])
                    verify.assert_called_with(self.path, device=model)
                    transfer.assert_called_with(self.path.resolve(), self.info, "usb1", flag == "--load-root",
                                                start_seat=False, device=model, mac_auto_link_local=False)

    def test_cli_rejects_ambiguous_operations_before_board_access(self):
        with patch.object(board, "verify_board") as verify, contextlib.redirect_stderr(io.StringIO()):
            for extra in (["--start-seat", "usb1"], ["--device", "akita"], ["--report", ""],
                          ["--report", "usb1", "--report", "usb2"], ["--load-root", "usb1", "--report", "usb2"]):
                for model in ("komodo", "husky"):
                    with self.subTest(extra=extra, model=model), self.assertRaises(SystemExit):
                        board.main([str(self.path), "--device", model, *extra])
            verify.assert_not_called()
        self.run.assert_not_called()

    def test_misrouted(self):
        self.link.side_effect = ValueError("wrong route")
        with self.assertRaises(ValueError):
            self.invoke()
        self.run.assert_not_called()

    @patch.object(board.sys, "platform", "darwin")
    def test_mac_source_change_stops_before_report(self):
        self.link.side_effect = ["169.254.3.4", "169.254.3.5"]
        self.run.return_value = self.ack
        with self.assertRaisesRegex(ValueError, "source address changed"), contextlib.redirect_stdout(io.StringIO()):
            board.transfer(self.path, self.info, "en17", True, mac_auto_link_local=True)
        self.assertEqual(self.run.call_count, 1)
