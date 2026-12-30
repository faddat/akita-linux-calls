# SPDX-License-Identifier: GPL-2.0-only
"""Synthetic early boot and mount table. No sockets, mounts, children or privilege changes."""
from contextlib import redirect_stdout
from hashlib import sha256
import io
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, Mock, call, patch

with patch.object(sys, "path", [str(Path(__file__).resolve().parents[1]), *sys.path]):
    from compact.desk import boot


SIZE = boot.transfer.MIN_SIZE
DATA = b"hsqs" + bytes(SIZE - 4)
DIGEST = sha256(DATA).hexdigest()
SPEC = f"{SIZE} {DIGEST}\n".encode()
LAN = ("eth0", "10.77.0.1")
USB = ("usb0", "169.254.42.1")


class DeskBoot(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()

        def replace(obj, name, *args, **kwargs):
            return self.enterContext(patch.object(obj, name, *args, **kwargs))

        # Absolute guest paths, including those built inside functions, stay
        # in this disposable tree. Only ordinary files and directories are real.
        def guest(name):
            return self.root / Path(name).relative_to("/")

        for name in ("HERE", "RUN", "WORK", "IMAGE", "LAYER", "USR", "HOME"):
            path = "/usr/local/lib/akita/compact/desk" if name == "HERE" else getattr(boot, name)
            replace(boot, name, guest(path))
        replace(boot, "Path", guest)
        boot.RUN.mkdir(mode=0o700, parents=True)
        boot.HERE.mkdir(parents=True)
        self.spec = boot.HERE / "apps.spec"
        self.spec.write_bytes(SPEC)
        self.spec.chmod(0o444)
        self.mode = guest("/etc/akita-compact-mode")
        self.mode.parent.mkdir()
        self.mode.write_text("virt\n")
        self.mounts = guest("/proc/self/mounts")
        self.mounts.parent.mkdir(parents=True)
        self.mounts.write_text("overlay / overlay rw 0 0\n")
        original_stat = Path.stat

        def metadata(path, *args, **kwargs):
            info = original_stat(path, *args, **kwargs)
            if path in (boot.RUN, self.spec):
                return os.stat_result((*info[:4], 0, 0, *info[6:]))
            if path == boot.HOME or boot.HOME in path.parents:
                return os.stat_result((*info[:4], 1000, 1000, *info[6:]))
            return info

        replace(Path, "stat", metadata)
        self.os = replace(boot, "os", Mock(path=os.path, X_OK=os.X_OK,
                                          waitstatus_to_exitcode=os.waitstatus_to_exitcode))
        self.os.getuid.return_value = self.os.geteuid.return_value = 0
        self.os.access.return_value = True

        def child_exit(status):
            raise SystemExit(status)

        self.os._exit.side_effect = child_exit
        self.limit = replace(boot, "resource", Mock(RLIMIT_FSIZE=1, RLIMIT_CORE=4))
        self.clock = replace(boot, "time", Mock())
        self.clock.monotonic.return_value = 0
        replace(boot, "sys", SimpleNamespace(argv=["boot.py"]))
        replace(boot.subprocess, "run", side_effect=AssertionError("unexpected external command"))
        self.link = replace(boot.link, "check", return_value=LAN)
        self.socket = replace(boot, "socket", Mock(AF_INET=2, SOCK_STREAM=1, SOL_SOCKET=1, SO_BINDTODEVICE=25))
        self.listener = MagicMock()
        self.socket.socket.return_value = self.listener
        self.listener.__enter__.return_value = self.listener
        self.conn = MagicMock()
        self.conn.__enter__.return_value = self.conn
        self.conn.getsockname.return_value = (LAN[1], boot.PORT)
        self.listener.accept.return_value = (self.conn, ("10.77.0.254", 45000))
        self.real_offered = boot.offered
        self.offered = replace(boot, "offered", return_value=True)
        self.receive = replace(boot.transfer, "receive")
        self.receipt = replace(boot.transfer, "receipt")
        self.real_samples = boot.samples
        self.samples = replace(boot, "samples")
        self.command = replace(boot, "command", side_effect=self.simulate)
        self.log = self.enterContext(redirect_stdout(io.StringIO()))

    def simulate(self, program, *args):
        if program == "/usr/bin/umount":
            return
        self.assertEqual(program, "/usr/bin/mount")
        _, _, kind, _, options, source, target = args
        self.assertIn(self.root, target.parents)
        if kind == "squashfs":
            (target / "format").write_bytes(b"akita-apps-1\n")
        if kind == "tmpfs":
            options = "rw," + options
        with self.mounts.open("a") as table:
            table.write(f"{source} {target} {kind} {options} 0 0\n")

    def test_spec_requires_exact_pinned_format_size_and_owner(self):
        self.assertEqual(boot.spec(self.spec), (SIZE, DIGEST))
        path = Mock()
        path.resolve.return_value = path
        info = SimpleNamespace(st_uid=0, st_gid=0, st_nlink=1, st_mode=stat.S_IFREG | 0o444, st_size=len(SPEC))
        path.lstat.return_value = info
        largest = boot.transfer.MAX_SIZE
        path.read_bytes.return_value = f"{largest} {DIGEST}\n".encode()
        self.assertEqual(boot.spec(path), (largest, DIGEST))
        for invalid in (b"0"+SPEC, SPEC[:-1], SPEC+b"\n", SPEC.upper(), SPEC.replace(b" ", b"  "),
                        f"{SIZE-1} {DIGEST}\n".encode(), f"{largest+1} {DIGEST}\n".encode()):
            path.read_bytes.return_value = invalid
            with self.assertRaises(ValueError):
                boot.spec(path)
        path.read_bytes.return_value = SPEC
        for key, value in (("st_size", 90), ("st_mode", stat.S_IFREG | 0o644), ("st_uid", 1000),
                           ("st_gid", 1000), ("st_nlink", 2), ("st_mode", stat.S_IFLNK | 0o444)):
            with patch.object(info, key, value), self.assertRaises(ValueError):
                boot.spec(path)
        path.resolve.return_value = self.spec
        with self.assertRaises(ValueError):
            boot.spec(path)

    def test_refuse_started_seat_modified_usr_and_existing_mounts_before_offer(self):
        boot.fresh()
        for path in (boot.RUN / "seat-started", boot.RUN / "compact-setup", boot.RUN / "upper/usr",
                     boot.Path("/run/user/1000")):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.symlink_to("absent")
            with self.subTest(item=path.name), self.assertRaises(ValueError):
                boot.fresh()
            path.unlink()
        for name in ("/usr", "/usr/lib"):
            self.mounts.write_text(f"layer {name} overlay ro 0 0\n")
            with self.assertRaises(ValueError):
                boot.fresh()
        self.mounts.write_text("overlay / overlay rw 0 0\n")
        boot.RUN.chmod(0o755)
        self.assertEqual(boot.main(), 0)
        self.assertEqual(self.log.getvalue(), "akita-desk: COMPACT_ONLY BOOT\n")
        self.link.assert_not_called()
        self.socket.socket.assert_not_called()

    def test_bounded_link_poll(self):
        for mode, limit in (("virt", 2), ("akita", 18)):
            self.link.side_effect = ValueError("link details")
            self.clock.monotonic.side_effect = [0, limit-.1, limit]
            with self.assertRaises(ValueError):
                boot.ready(mode)
            self.clock.sleep.assert_called_once_with(.2)
            self.clock.sleep.reset_mock()
        self.clock.monotonic.side_effect = [0, .2]
        self.link.side_effect = [ValueError(), USB]
        self.assertEqual(boot.ready("akita"), USB)

    def test_listener_binds_device_and_address_and_checks_link_after_accept(self):
        for mode, link, source, timeout in (("virt", LAN, "10.77.0.254", 18), ("akita", USB, "169.254.42.2", 40)):
            self.link.return_value = link
            self.conn.getsockname.return_value = (link[1], boot.PORT)
            self.listener.accept.return_value = (self.conn, (source, 45000))
            self.assertIs(boot.listen(mode, *link), self.conn)
            self.socket.socket.assert_called_with(2, 1)
            self.assertEqual(self.listener.method_calls, [
                call.setsockopt(1, 25, link[0].encode()+b"\0"), call.bind((link[1], 24829)),
                call.listen(1), call.settimeout(timeout), call.accept()])
            self.listener.__exit__.assert_called_once()
            self.listener.reset_mock()
            self.link.assert_called_with(mode)
            self.conn.setblocking.assert_called_with(True)
            self.conn.close.assert_not_called()
        self.offered.assert_called_once_with(self.conn, 40)

    def test_disconnected_usb_retry_shares_the_original_deadline(self):
        self.link.return_value = USB
        stale = Mock()
        for conn in (self.conn, stale):
            conn.getsockname.return_value = (USB[1], boot.PORT)
        self.listener.accept.side_effect = [(stale, ("169.254.42.2", 45000)), (self.conn, ("169.254.42.2", 45001))]
        self.offered.side_effect = [False, True]
        self.clock.monotonic.side_effect = [10, 10, 19]
        self.assertIs(boot.listen("akita", *USB), self.conn)
        self.assertEqual(self.offered.call_args_list, [call(stale, 50), call(self.conn, 50)])
        self.assertEqual(self.listener.settimeout.call_args_list, [call(40), call(31)])
        stale.close.assert_called_once()
        stale.setblocking.assert_not_called()
        self.conn.close.assert_not_called()
        self.link.assert_called_once_with("akita")
        self.assertEqual(self.log.getvalue(), "akita-desk: LISTEN\n")

    def test_usb_offer_poll_rejects_disconnect_without_reading_peer_bytes(self):
        poll = Mock(POLLIN=1, POLLRDHUP=0x2000)
        self.clock.monotonic.return_value = 38.5
        with patch.object(boot, "select", poll):
            for events in ([], [(7, 0x2000)], [(7, 0x2001)], [(7, 1)]):
                poller = poll.poll.return_value
                poller.poll.return_value = events
                self.assertEqual(self.real_offered(self.conn, 40), events == [(7, 1)])
                poller.register.assert_called_with(self.conn, 0x2001)
                poller.poll.assert_called_with(1500)
        self.conn.recv.assert_not_called()

    def test_disconnected_usb_does_not_extend_the_listen_window(self):
        self.conn.getsockname.return_value = (USB[1], boot.PORT)
        self.listener.accept.return_value = (self.conn, ("169.254.42.2", 45000))
        self.offered.return_value = False
        self.clock.monotonic.side_effect = [0, 39, 40]
        with self.assertRaises(ValueError):
            boot.listen("akita", *USB)
        self.listener.settimeout.assert_called_once_with(1)
        self.listener.accept.assert_called_once()
        self.conn.close.assert_called_once()
        self.link.assert_not_called()

    def test_refuse_wrong_socket_endpoint_peer_or_rechecked_adapter(self):
        for local, peer, after in ((("0.0.0.0", boot.PORT), "10.77.0.254", LAN),
                                   ((LAN[1], 1), "10.77.0.254", LAN),
                                   ((LAN[1], boot.PORT), "10.77.0.2", LAN),
                                   ((LAN[1], boot.PORT), "10.77.0.254", ("eth1", LAN[1]))):
            self.conn.getsockname.return_value = local
            self.listener.accept.return_value = (self.conn, (peer, 45000))
            self.link.return_value = after
            with self.assertRaises(ValueError):
                boot.listen("virt", *LAN)
            self.conn.close.assert_called_once()
            self.conn.reset_mock()
        self.conn.setblocking.assert_not_called()

    def test_child_drops_privileges_limits_size_and_defers_receipt(self):
        self.os.fork.return_value = 0
        self.os.getresuid.return_value = self.os.getresgid.return_value = (65534,)*3
        self.os.getgroups.return_value = []
        self.os.attach_mock(self.limit.setrlimit, "limit")
        self.os.attach_mock(self.receive, "receive")
        stream = io.BytesIO()
        with self.assertRaises(SystemExit) as done:
            boot.ingest(self.conn, stream, SIZE, DIGEST)
        self.assertEqual(done.exception.code, 0)
        self.assertEqual(self.os.method_calls, [
            call.fork(), call.setgroups([]), call.setresgid(65534, 65534, 65534),
            call.setresuid(65534, 65534, 65534), call.getresuid(), call.getresgid(), call.getgroups(),
            call.limit(1, (SIZE, SIZE)), call.receive(self.conn, stream, SIZE, DIGEST, timeout=165, acknowledge=False),
            call._exit(0)])
        self.receive.reset_mock()
        self.os.getgroups.return_value = [0]
        with self.assertRaises(SystemExit) as failed:
            boot.ingest(self.conn, stream, SIZE, DIGEST)
        self.assertEqual(failed.exception.code, 1)
        self.receive.assert_not_called()

    def test_parent_rehashes_actual_bytes_before_sealing(self):
        self.os.fork.return_value = 31
        self.os.waitpid.return_value = (31, 0)
        meta = SimpleNamespace(st_size=SIZE, st_nlink=1, st_uid=0, st_mode=stat.S_IFREG | 0o600)
        self.os.fstat.return_value = meta
        with (self.root / "received").open("x+b", buffering=0) as stream:
            stream.write(DATA)
            for attr, value in (("st_uid", 65534), ("st_size", SIZE-1), ("st_nlink", 2), ("st_mode", stat.S_IFDIR)):
                with patch.object(meta, attr, value), self.assertRaises(ValueError):
                    boot.ingest(self.conn, stream, SIZE, DIGEST)
            for result in ((32, 0), (31, 256)):
                with patch.object(self.os, "waitpid", return_value=result), self.assertRaises(ValueError):
                    boot.ingest(self.conn, stream, SIZE, DIGEST)
            with self.assertRaises(ValueError):
                boot.ingest(self.conn, stream, SIZE, "0"*64)
            self.os.fchmod.assert_not_called()
            stream.seek(SIZE)
            boot.ingest(self.conn, stream, SIZE, DIGEST)
            self.os.waitpid.assert_called_with(31, 0)
            self.os.fchmod.assert_called_once_with(stream.fileno(), 0o400)
            self.receive.assert_not_called()

    def test_activate_rolls_back_in_reverse_even_if_one_unmount_fails(self):
        def fail_first(program, *args):
            if program == "/usr/bin/umount" and args[-1] == boot.USR:
                raise subprocess.TimeoutExpired("umount", 8)
            self.simulate(program, *args)

        self.command.side_effect = fail_first
        self.samples.side_effect = ValueError("bad sample")
        with patch.object(boot, "ingest"):
            self.assertEqual(boot.main(), 1)
        self.assertEqual(self.log.getvalue(), "akita-desk: LISTEN\nakita-desk: ROLLBACK_FAILED\n")
        self.assertEqual(self.command.call_args_list[-3:], [
            call("/usr/bin/umount", "-i", "-l", item) for item in (boot.USR, boot.LAYER, boot.WORK)])
        self.receipt.assert_not_called()

    def test_activate_rechecks_freshness_between_receive_and_mount(self):
        def stale(*_):
            (boot.RUN / "compact-setup").touch()

        with patch.object(boot, "ingest", side_effect=stale), self.assertRaises(ValueError):
            boot.activate(self.conn, "virt", *LAN, SIZE, DIGEST)
        self.link.assert_called_once_with("virt")
        self.assertEqual(len(self.command.call_args_list), 2)
        self.command.assert_called_with("/usr/bin/umount", "-i", "-l", boot.WORK)
        self.samples.assert_not_called()

    def test_invalid_pack_marker_never_hides_usr(self):
        def wrong_format(*args):
            self.simulate(*args)
            if "squashfs" in args:
                (boot.LAYER / "format").write_bytes(b"akita-apps-2\n")

        self.command.side_effect = wrong_format
        with patch.object(boot, "ingest"):
            self.assertEqual(boot.main(), 0)
        self.assertEqual(self.log.getvalue(), "akita-desk: LISTEN\nakita-desk: COMPACT_ONLY LOAD\n")
        self.assertEqual(self.command.call_args_list[2:], [
            call("/usr/bin/umount", "-i", "-l", item) for item in (boot.LAYER, boot.WORK)])
        self.samples.assert_not_called()
        self.receipt.assert_not_called()

    def test_sample_collision_preserves_existing_home_and_rolls_back_new_files(self):
        previous = boot.HOME / boot.ASSETS[-1]
        previous.parent.mkdir(parents=True)
        previous.write_bytes(b"original")
        (boot.HOME / ".config").mkdir()

        def collision(*args):
            for name in boot.ASSETS:
                source = boot.LAYER / "samples" / name
                source.parent.mkdir(parents=True)
                source.write_bytes(b"fixture")
            return self.real_samples(*args)

        self.samples.side_effect = collision
        with patch.object(boot, "ingest"):
            self.assertEqual(boot.main(), 0)
        self.samples.assert_called_once()
        self.assertEqual(self.log.getvalue(), "akita-desk: LISTEN\nakita-desk: COMPACT_ONLY LOAD\n")
        self.assertEqual(self.os.fchown.call_count, 4)  # two defaults and two media files preceded the collision
        self.assertEqual(set(boot.HOME.rglob("*")), {previous, previous.parent, boot.HOME / ".config"})
        self.assertEqual(previous.read_bytes(), b"original")
        self.receipt.assert_not_called()

    def test_success_order_and_lower_priority_application_layer(self):
        def acknowledge(conn):
            self.assertIs(conn, self.conn)
            self.assertEqual(self.log.getvalue(), "akita-desk: LISTEN\nakita-desk: APPS_READY\n")
            self.samples.assert_called_once()
            self.conn.__exit__.assert_not_called()

        self.receipt.side_effect = acknowledge
        with patch.object(boot, "ingest"):
            self.assertEqual(boot.main(), 0)
        self.assertEqual(self.log.getvalue(), "akita-desk: LISTEN\nakita-desk: APPS_READY\n")
        self.assertEqual(self.command.call_args_list, [
            call("/usr/bin/mount", "-i", "-t", "tmpfs", "-o",
                 f"size={SIZE+(4 << 20)},mode=0700,nodev,nosuid,noexec", "tmpfs", boot.WORK),
            call("/usr/bin/mount", "-i", "-t", "squashfs", "-o", "ro,nodev,nosuid,loop", boot.IMAGE, boot.LAYER),
            call("/usr/bin/mount", "-i", "-t", "overlay", "-o",
                 f"ro,nodev,lowerdir={boot.RUN}/lower/usr:{boot.LAYER}/usr", "overlay", boot.USR)])
        self.receipt.assert_called_once_with(self.conn)
        self.conn.__exit__.assert_called_once()
        self.os.umask.assert_called_once_with(0o077)
        self.limit.setrlimit.assert_called_once_with(4, (0, 0))

    def test_private_fallback_at_each_phase_without_receipt(self):
        for phase, target in (("BOOT", "fresh"), ("LINK", "ready"), ("OFFER", "listen"), ("LOAD", "activate")):
            self.log.seek(0)
            self.log.truncate()
            with patch.object(boot, target, side_effect=TimeoutError("private details")):
                self.assertEqual(boot.main(), 0)
            prefix = "akita-desk: LISTEN\n" if phase == "LOAD" else ""
            self.assertEqual(self.log.getvalue(), prefix+f"akita-desk: COMPACT_ONLY {phase}\n")
        self.receipt.assert_not_called()

    def test_accept_timeout_closes_listener_without_activation(self):
        self.listener.accept.side_effect = TimeoutError("no peer")
        self.assertEqual(boot.main(), 0)
        self.assertEqual(self.log.getvalue(), "akita-desk: LISTEN\nakita-desk: COMPACT_ONLY OFFER\n")
        self.listener.__exit__.assert_called_once()
        self.command.assert_not_called()
        self.receipt.assert_not_called()

    def test_lost_receipt_preserves_activated_desktop(self):
        self.receipt.side_effect = boot.transfer.TransferError()
        with patch.object(boot, "activate") as activate:
            self.assertEqual(boot.main(), 0)
        activate.assert_called_once_with(self.conn, "virt", *LAN, SIZE, DIGEST)
        self.assertEqual(self.log.getvalue(),
                         "akita-desk: LISTEN\nakita-desk: APPS_READY\nakita-desk: RECEIPT_LOST\n")
