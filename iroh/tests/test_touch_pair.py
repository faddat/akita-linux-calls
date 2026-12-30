# SPDX-License-Identifier: GPL-2.0-only
"""Offline Iroh Check pairing tests. Only temporary files and inert endpoints."""

import asyncio
from contextlib import ExitStack, redirect_stdout
import hashlib
import io
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch


IROH = Path(__file__).resolve().parents[1]
# Both entry points adjust the search path when deployed. Isolate these imports
# from the other host-side test programs discovered in this same interpreter.
with patch.object(sys, "path", [str(IROH), str(IROH / "client"), *sys.path]), patch.dict(sys.modules):
    from touch import install, mac, pair, responder
    with patch.dict(sys.modules, {"pair": pair}):
        from touch import launch


HOST = "169.254.136.17"
LOCAL, REMOTE = "ab" * 32, "cd" * 32
PCM = bytes(160000)
RELEASE = "7.3.0-rc6-akita-lab2-03014b76-display330-tmu"
CONFIG = json.dumps({"host": HOST, "peer": LOCAL}).encode()


class Offline(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.path = Path(self.stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.stdout = self.stack.enter_context(redirect_stdout(io.StringIO()))
        # A missed mock must fail instead of starting SSH, ip, a helper or a codec.
        self.replace(subprocess, "Popen", Mock(side_effect=AssertionError("unexpected process")))
        self.replace(mac.voice, "_opus", Mock(side_effect=AssertionError("unexpected codec")))

    def replace(self, obj, name, value):
        return self.stack.enter_context(patch.object(obj, name, value))


class PairTests(Offline):
    def test_link_local_bounds_and_fixed_device_addresses(self):
        for value in ("169.254.1.0", HOST, "169.254.254.255"):
            self.assertEqual(pair.address(value), value)
        for value in (None, 123, "169.254.0.255", "169.254.255.0", "169.254.42.1",
                      "169.254.43.1", "169.254.44.1", "127.0.0.1", "10.1.0.1", "fe80::1",
                      HOST + "/16", HOST + ":7791", HOST + "\n", "169.254.01.2"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                pair.address(value)

    def test_identity_and_exact_opposite_udp_endpoints(self):
        key = self.path / "placeholder"
        common = [pair.BINARY, "run", "--key", str(key), "--peer-id", LOCAL, "--bind"]
        phone, host = "169.254.42.1:7791", HOST + ":7791"
        for on_phone, start, end in ((True, phone, host), (False, host, phone)):
            self.assertEqual(pair.command(pair.BINARY, key, LOCAL, HOST, phone=on_phone),
                             common + [start, "--peer-addr", end])
            for value in (None, LOCAL.upper(), LOCAL[:-1], LOCAL + "a", LOCAL + "\n", "z" * 64):
                with self.assertRaises(ValueError):
                    pair.command(pair.BINARY, key, value, HOST, phone=on_phone)

    def test_keygen_bound_and_private_metadata(self):
        key = self.path / "placeholder"
        output = self.replace(subprocess, "check_output", Mock(return_value=LOCAL + "\n"))
        self.path.chmod(0o750)
        with self.assertRaises(ValueError):
            pair.keygen(pair.BINARY, key)
        output.assert_not_called()
        self.path.chmod(0o700)
        key.write_bytes(bytes(32))
        key.chmod(0o600)
        self.assertEqual(pair.keygen(pair.BINARY, key), LOCAL)
        output.assert_called_once_with([pair.BINARY, "keygen", "--key", str(key)],
                                       stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                       timeout=8, text=True)
        output.return_value = LOCAL + "\nextra\n"
        with self.assertRaises(ValueError):
            pair.keygen(pair.BINARY, key)
        output.return_value = LOCAL
        with patch.object(pair.os, "geteuid", return_value=os.geteuid() + 1), self.assertRaises(ValueError):
            pair.private(key, 0o600, 32)
        for mode, size in ((0o644, 32), (0o600, 31), (0o600, 33)):
            key.write_bytes(bytes(size))
            key.chmod(mode)
            with self.assertRaises(ValueError):
                pair.keygen(pair.BINARY, key)
        key.write_bytes(bytes(32))
        alias = self.path / "alias"
        alias.symlink_to(key)
        with self.assertRaises(ValueError):
            pair.private(alias, 0o600, 32)
        alias.unlink()
        os.link(key, alias)
        with self.assertRaises(ValueError):
            pair.private(key, 0o600, 32)


class PackageTests(Offline):
    def test_exact_package_and_bounds(self):
        data = mac.package(PCM)
        files = install.parse(data.ljust(400000))
        self.assertEqual(set(files), {"app.py", "launch.py", "pair.py", "synthetic.py",
                                      "style.css", "iroh-check.svg", "synthetic.pcm", pair.APP})
        for name, contents in files.items():
            self.assertEqual(contents, PCM if name == "synthetic.pcm" else (mac.HERE / name).read_bytes())
        for wrong in (PCM[:-1], PCM + b"x"):
            with self.assertRaises(ValueError):
                mac.package(wrong)
        original = json.loads(data)
        missing = original.copy()
        missing.pop("launch.py")
        for package in (missing, [], original | {"../extra": "eA=="},
                        original | {"synthetic.pcm": "eA=="}, original | {"app.py": ""},
                        original | {"style.css": "eA==!"}):
            with self.assertRaises(ValueError):
                install.parse(json.dumps(package).encode())
        for invalid in (data.ljust(400001), b'{"app.py":"eA==",' + data[1:]):
            with self.assertRaises(ValueError):
                install.parse(invalid)

    def sandbox(self):
        self.root = self.replace(install, "ROOT", self.path / "program")
        self.desktop = self.replace(install, "DESKTOP", self.path / pair.APP)
        self.seat = self.path / "seat"
        self.seat.mkdir()
        self.transport = self.path / "transport"
        self.transport.write_text("akita usb0 169.254.42.1\n")
        files = install.parse(mac.package(PCM))
        run = {"/run/akita/seat-started": self.seat, "/run/akita/transport": self.transport}
        self.replace(install, "Path", run.__getitem__)
        self.owner = self.replace(install.os, "geteuid", Mock(return_value=0))
        self.foreign = None
        lstat = Path.lstat

        def sandbox_stat(path):
            # All ancestors outside our private tree are synthetic.
            if not path.is_relative_to(self.path):
                return SimpleNamespace(st_uid=0, st_mode=stat.S_IFDIR | 0o755)
            st = lstat(path)
            return SimpleNamespace(st_uid=1000 if path == self.foreign else 0,
                                   st_mode=st.st_mode, st_nlink=st.st_nlink, st_size=st.st_size)

        self.replace(Path, "lstat", sandbox_stat)
        self.stack.callback(os.umask, os.umask(0o022))
        return files

    def test_seat_transport_and_ancestor_guards(self):
        files = self.sandbox()
        self.owner.return_value = 1000
        with self.assertRaises(ValueError):
            install.install(files)
        self.owner.return_value = 0
        self.seat.rmdir()
        with self.assertRaises(ValueError):
            install.install(files)
        self.seat.mkdir()
        for wrong in ("husky usb0 169.254.44.1", "akita eth0 169.254.42.1"):
            self.transport.write_text(wrong)
            with self.assertRaises(ValueError):
                install.install(files)
        self.transport.write_text("akita usb0 169.254.42.1\n")
        self.path.chmod(0o770)
        with self.assertRaises(ValueError):
            install.install(files)
        self.assertFalse(self.root.exists())
        self.assertFalse(self.desktop.exists())

    def test_idempotence_and_collision_before_any_write(self):
        files = self.sandbox()
        self.desktop.write_bytes(b"!" * len(files[pair.APP]))
        with self.assertRaises(ValueError):
            install.install(files)
        self.assertFalse(self.root.exists())
        self.desktop.unlink()
        install.install(files)
        paths = [self.desktop, *self.root.iterdir()]
        before = {path: path.stat().st_ino for path in paths}
        install.install(files)
        self.assertEqual({path: path.stat().st_ino for path in paths}, before)
        for path in paths:
            self.assertEqual(path.read_bytes(), files[path.name])
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o644)
        self.desktop.unlink()
        extra = self.root / "other"
        extra.touch()
        with self.assertRaises(ValueError):
            install.install(files)
        extra.unlink()
        app = self.root / "app.py"
        self.foreign = app
        with self.assertRaises(ValueError):
            install.install(files)
        self.foreign = None
        app.chmod(0o666)
        with self.assertRaises(ValueError):
            install.install(files)
        app.chmod(0o644)
        alias = self.path / "alias"
        os.link(app, alias)
        with self.assertRaises(ValueError):
            install.install(files)
        app.unlink()
        app.symlink_to(alias)
        with self.assertRaises(ValueError):
            install.install(files)
        self.assertFalse(self.desktop.exists())


class LauncherTests(Offline):
    addr = {"family": "inet", "local": pair.PHONE, "prefixlen": 16}
    entry = {"ifname": "usb0", "flags": ["UP", "LOWER_UP"], "addr_info": [addr]}
    route = {"dst": HOST, "dev": "usb0", "prefsrc": pair.PHONE}

    def test_only_one_direct_route_with_consistent_sources(self):
        for source in ({"prefsrc": pair.PHONE}, {"from": pair.PHONE},
                       {"prefsrc": pair.PHONE, "from": pair.PHONE}):
            route = {"dst": HOST, "dev": "usb0", **source}
            launch.route_ok([self.entry], [route], [], [], HOST)
        for changes in ({"dst": "169.254.9.1"}, {"dev": "eth0"}, {"type": "local"},
                        {"gateway": HOST}, {"via": HOST}, {"prefsrc": HOST}, {"from": HOST},
                        {"from": pair.PHONE, "prefsrc": HOST}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                launch.route_ok([self.entry], [self.route | changes], [], [], HOST)
        for changes in ({"flags": ["UP"]}, {"flags": ["LOWER_UP"]}, {"ifname": "wlan0"},
                        {"addr_info": [self.addr] * 2}, {"addr_info": [self.addr | {"local": HOST}]},
                        {"addr_info": [self.addr | {"prefixlen": 24}]}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                launch.route_ok([self.entry | changes], [self.route], [], [], HOST)
        for entries, routes, v4, v6 in (
                ([], [self.route], [], []), ([self.entry] * 2, [self.route], [], []),
                ([self.entry], [], [], []), ([self.entry], [self.route] * 2, [], []),
                ([self.entry], [{"dst": HOST, "dev": "usb0"}], [], []),
                ([self.entry], [self.route], [{}], []), ([self.entry], [self.route], [], [{}])):
            with self.assertRaises(ValueError):
                launch.route_ok(entries, routes, v4, v6, HOST)

    def test_ip_queries_are_local_read_only_and_bounded(self):
        responses = [json.dumps(x).encode() for x in ([self.entry], [self.route], [], [])]
        output = self.replace(subprocess, "check_output", Mock(side_effect=responses))
        launch.check_route(HOST)
        expected = (["-4", "addr", "show", "dev", "usb0"], ["-4", "route", "get", HOST],
                    ["-4", "route", "show", "default"], ["-6", "route", "show", "default"])
        self.assertEqual(output.call_args_list, [
            call(["/usr/bin/ip", "-j", *args], stdin=subprocess.DEVNULL,
                 stderr=subprocess.DEVNULL, timeout=3) for args in expected])

    def test_config_strict_fields_and_size(self):
        self.assertEqual(launch.parse_config(CONFIG.ljust(512)), json.loads(CONFIG))
        for data in (CONFIG.ljust(513), b'{"host":"other",' + CONFIG[1:],
                     b'{"extra":1,' + CONFIG[1:], b"[]", b"{}", CONFIG.replace(HOST.encode(), b"10.0.0.2"),
                     CONFIG.replace(LOCAL.encode(), b"no")):
            with self.assertRaises(ValueError):
                launch.parse_config(data)

    def test_pairing_only_publishes_after_route_and_screen_checks(self):
        self.stack.callback(os.umask, os.umask(0o077))
        route = self.replace(launch, "check_route", Mock())
        favorite = self.replace(launch, "pin_favorite", Mock())
        key, config = self.path / "identity", self.path / "peer.json"
        key.write_bytes(b"old")
        config.write_bytes(b"old")

        def fake_keygen(binary, placeholder):
            self.assertEqual(binary, pair.BINARY)
            self.assertEqual(placeholder.parent.parent, self.path)
            placeholder.write_bytes(bytes(32))
            return REMOTE

        generate = self.replace(launch, "keygen", Mock(return_value=LOCAL))

        def provision(data=CONFIG):
            with patch.object(sys, "stdin", SimpleNamespace(buffer=io.BytesIO(data))):
                launch.provision(self.path)

        with self.assertRaises(ValueError):
            provision(CONFIG.ljust(514))
        route.assert_not_called()
        route.side_effect = ValueError()
        with self.assertRaises(ValueError):
            provision()
        generate.assert_not_called()
        route.side_effect = None
        with self.assertRaises(ValueError):
            provision()  # The generated ID equals the supplied peer.
        favorite.assert_not_called()
        generate.side_effect = fake_keygen
        favorite.side_effect = ValueError()
        with self.assertRaises(ValueError):
            provision()
        self.assertEqual((key.read_bytes(), config.read_bytes()), (b"old", b"old"))
        self.assertEqual(self.stdout.getvalue(), "")
        self.assertEqual(set(self.path.iterdir()), {key, config})
        favorite.side_effect = None
        provision()
        route.assert_called_with(HOST)
        self.assertEqual(json.loads(config.read_bytes()), json.loads(CONFIG))
        self.assertEqual(stat.S_IMODE(config.stat().st_mode), 0o600)
        self.assertEqual(self.stdout.getvalue(), REMOTE + "\n")

    def test_favorite_requires_system_desktop_and_screen_lock(self):
        gio, settings, screen = Mock(), Mock(), Mock()
        gio.Settings.new.side_effect = {"sm.puri.phosh": settings,
                                        "org.gnome.desktop.screensaver": screen}.__getitem__
        item = gio.DesktopAppInfo.new.return_value
        self.stack.enter_context(patch.dict(sys.modules, {"gi": Mock(),
                                                         "gi.repository": SimpleNamespace(Gio=gio)}))
        item.get_filename.return_value = "/tmp/" + pair.APP
        with self.assertRaises(ValueError):
            launch.pin_favorite()
        item.get_filename.return_value = str(install.DESKTOP)
        screen.get_boolean.return_value = False
        with self.assertRaises(ValueError):
            launch.pin_favorite()
        settings.set_strv.assert_not_called()
        screen.get_boolean.return_value = True
        pinned = [pair.APP, "original"]
        settings.get_strv.side_effect = [["original"], pinned, pinned, pinned]
        launch.pin_favorite()
        launch.pin_favorite()
        screen.get_boolean.assert_called_with("lock-enabled")
        settings.set_strv.assert_called_once_with("favorites", pinned)
        gio.Settings.sync.assert_called_once()

    def test_seat_preflight_requires_private_saved_pair_without_starting_ui(self):
        self.stack.callback(os.umask, os.umask(0o077))
        root = self.path
        runtime = root / "akita-iroh-check"
        runtime.mkdir(mode=0o700)
        config = runtime / "peer.json"
        config.write_bytes(CONFIG)
        key = runtime / "identity"
        key.write_bytes(bytes(32))
        pcm = root / "synthetic.pcm"
        pcm.write_bytes(PCM)
        self.replace(launch, "Path", {"/run/user/1000": root}.__getitem__)
        self.replace(launch, "HERE", root)
        self.replace(launch, "resource", Mock())
        self.replace(launch, "sys", SimpleNamespace(argv=["launch.py", "--check"]))
        env = {"XDG_RUNTIME_DIR": str(root)}
        self.replace(launch, "os", SimpleNamespace(**(vars(os) | {"geteuid": lambda: 1000, "environ": env})))
        route = self.replace(launch, "check_route", Mock())
        lock = self.replace(launch.fcntl, "flock", Mock())
        app, codec = Mock(), Mock()
        self.stack.enter_context(patch.dict(sys.modules, {"app": app, "voice": codec, "synthetic": Mock()}))
        config.chmod(0o644)
        with self.assertRaises(ValueError):
            launch.main()
        config.chmod(0o600)
        config.write_bytes(CONFIG.ljust(513))
        with self.assertRaises(ValueError):
            launch.main()
        route.assert_not_called()
        config.write_bytes(CONFIG)
        key.chmod(0o640)
        with self.assertRaises(ValueError):
            launch.main()
        key.chmod(0o600)
        pcm.write_bytes(PCM[:-1])
        with self.assertRaises(ValueError):
            launch.main()
        codec._opus.assert_not_called()
        pcm.write_bytes(PCM)
        launch.main()
        route.assert_called_with(HOST)
        self.assertEqual(lock.call_args.args[1], launch.fcntl.LOCK_SH | launch.fcntl.LOCK_NB)
        codec._opus.assert_called_once()
        self.assertEqual(self.stdout.getvalue(), "AKITA_IROH_CHECK_READY\n")
        launch.sys.argv[1] = "--pair"
        with patch.object(launch, "provision") as provision:
            launch.main()
            provision.assert_called_once_with(runtime)
        self.assertEqual(lock.call_args.args[1], launch.fcntl.LOCK_EX | launch.fcntl.LOCK_NB)
        app.run.assert_not_called()


class MacTests(Offline):
    def test_header_requires_akita_seat_and_matching_files(self):
        for release in ("7.3.0-husky-ram-test", RELEASE + "-komodo-ram-test",
                        RELEASE + "\ntrue", RELEASE + " ", RELEASE + ";true"):
            with self.assertRaises(ValueError):
                mac.header(release)
        header = mac.header(RELEASE)
        self.assertTrue(header.startswith(mac.board.REPORT))
        for guard in ('set -eu', 'test "$(id -u)" = 0', 'test "$(id -u handset)" = 1000',
                      'test "$(uname -r)" = ' + RELEASE, "test -d /run/akita/seat-started",
                      "systemctl -q is-active phosh.service", "test -S /run/user/1000/bus",
                      "test -S /run/user/1000/wayland-0", "ulimit -c 0", "test -x " + pair.BINARY):
            self.assertIn(guard, header.splitlines())
        for path in (pair.BINARY, mac.usb.PHONE_CODEC, "/usr/local/lib/akita/iroh/session.py"):
            checks = [f"test -f /run/akita/lower{path}", f"test -f {path}",
                      f"lower=$(sha256sum </run/akita/lower{path})", f"live=$(sha256sum <{path})",
                      'test -n "$lower"', 'test "$lower" = "$live"']
            self.assertIn("\n".join(checks), header)
            if path.endswith(".py"):
                digest = hashlib.sha256((IROH / "client" / Path(path).name).read_bytes()).hexdigest()
                self.assertIn(f"'{digest}  {path}' | sha256sum -c --status -", header)

    def test_exchange_pins_prefix_and_timeout(self):
        prefix = f"AKITA_MANJARO {RELEASE}\n".encode()
        output = self.replace(subprocess, "check_output", Mock(return_value=prefix + b"answer"))
        args = ["ssh", "pinned", "old-body"], self.path, {"release": RELEASE}, "body", b"payload"
        self.assertEqual(mac.exchange(*args), b"answer")
        output.assert_called_once_with(["ssh", "pinned", mac.header(RELEASE) + "body"],
                                       cwd=self.path, input=b"payload", timeout=24,
                                       stderr=subprocess.DEVNULL)
        for wrong in (b"", b"unexpected\n" + prefix, prefix.replace(b"AKITA", b"HUSKY"),
                      prefix[:-1], prefix[:-1] + b"-other\n"):
            output.return_value = wrong
            with self.assertRaises(ValueError):
                mac.exchange(*args)

    def test_provision_checks_before_exchange_and_requires_exact_receipt(self):
        ok = f"{REMOTE}\nAKITA_IROH_CHECK_READY\n".encode()
        exchange = self.replace(mac, "exchange", Mock())
        args = (["ssh", "fake"], self.path, {"release": RELEASE}, PCM)
        for host, public in ((pair.PHONE, LOCAL), (HOST, LOCAL.upper())):
            with self.assertRaises(ValueError):
                mac.provision(*args, host, public)
        exchange.assert_not_called()
        for first, second in ((b"unexpected", ok), (b"", b""), (b"", ok + b"extra"),
                              (b"", ok.replace(b"READY", b"OTHER")), (b"", ok[:-1]),
                              (b"", ok.replace(REMOTE.encode(), LOCAL.encode())),
                              (b"", ok.replace(REMOTE.encode(), b"bad"))):
            exchange.reset_mock()
            exchange.side_effect = [first, second]
            with self.assertRaises(ValueError):
                mac.provision(*args, HOST, LOCAL)
            self.assertEqual(exchange.call_count, 1 if first else 2)
        exchange.reset_mock()
        exchange.side_effect = [b"", ok]
        self.assertEqual(mac.provision(*args, HOST, LOCAL), REMOTE)
        copy, setup = exchange.call_args_list
        body, data = copy.args[-2:]
        self.assertTrue(body.startswith("exec /usr/bin/python3 -I -B -c "))
        self.assertTrue(body.endswith(" " + hashlib.sha256(data).hexdigest()))
        self.assertEqual(install.parse(data)["synthetic.pcm"], PCM)
        self.assertIn("runuser -u handset", mac.LAUNCH)
        self.assertEqual(setup.args[-2], mac.LAUNCH + " --pair\nexec " + mac.LAUNCH + " --check")
        self.assertEqual(json.loads(setup.args[-1]), json.loads(CONFIG))

    def mock_run(self):
        self.helper = self.path / "dummy-helper"
        self.helper.touch(mode=0o700)
        (self.path / "client").touch()
        darwin = SimpleNamespace(platform="darwin")
        self.replace(mac, "sys", darwin)
        self.replace(mac.board, "sys", darwin)
        self.replace(mac, "os", SimpleNamespace(geteuid=lambda: 1000, access=os.access, X_OK=os.X_OK))
        self.replace(mac.voice, "_opus", Mock())
        self.samples = self.replace(mac.usb, "private_sample", Mock(return_value=PCM))
        self.info = {"host_pub": "ssh-ed25519 YQ== ignored", "release": RELEASE}
        self.verify = self.replace(mac.board, "verify_board", Mock(return_value=self.info))
        self.link = self.replace(mac.usb, "link", Mock(return_value=HOST))
        self.replace(mac.pair, "keygen", Mock(return_value=LOCAL))
        self.lock = self.replace(mac.fcntl, "flock", Mock())
        self.publish = self.replace(mac, "provision", Mock(return_value=REMOTE))
        self.serve = self.replace(mac, "responder", SimpleNamespace(serve=Mock())).serve
        self.replace(mac, "asyncio", SimpleNamespace(run=Mock()))
        return SimpleNamespace(board=self.path, samples=self.path, helper=self.helper,
                               interface="en42", minutes=1)

    def test_window_bounds_and_pinned_session(self):
        args = self.mock_run()
        for args.minutes in (0, 61):
            with self.assertRaises(ValueError):
                mac.run(args)
        self.samples.assert_not_called()

        def publish(ssh, folder, info, pcm, source, public):
            self.assertEqual(ssh[ssh.index("-b") + 1], HOST)
            self.assertIn("StrictHostKeyChecking=yes", ssh)
            self.assertIn("IdentityAgent=none", ssh)
            self.assertIn("root@" + pair.PHONE, ssh)
            line = next(option for option in ssh if option.startswith("UserKnownHostsFile="))
            self.hosts = Path(line.split('"')[1])
            self.assertEqual(self.hosts.read_text(), f"{mac.board.ALIAS} ssh-ed25519 YQ==\n")
            self.assertEqual((folder, info, source, public), (self.path, self.info, HOST, LOCAL))
            return REMOTE

        self.publish.side_effect = publish
        for args.minutes in (1, 60):
            mac.run(args)
            self.assertFalse(self.hosts.exists())
            self.verify.assert_called_with(self.path, device="akita")
            self.assertEqual(self.lock.call_args.args[1], mac.fcntl.LOCK_EX | mac.fcntl.LOCK_NB)
            argv, clip, seconds, validate = self.serve.call_args.args
            self.assertEqual((seconds, clip), (args.minutes * 60, PCM))
            self.assertEqual(argv, pair.command(self.helper, argv[3], REMOTE, HOST, phone=False))
            validate()
        self.assertNotIn(LOCAL, self.stdout.getvalue())
        self.assertNotIn(REMOTE, self.stdout.getvalue())

    def test_link_drift_and_malformed_board_stop_session(self):
        args = self.mock_run()
        for values, published in (([HOST, "169.254.2.9"], False), ([HOST, HOST, "169.254.2.9"], True)):
            self.link.side_effect = values
            with self.assertRaises(ValueError):
                mac.run(args)
            self.assertEqual(self.publish.called, published)
            self.publish.reset_mock()
        self.link.side_effect = None
        self.info["host_pub"] = "ssh-rsa YQ=="
        with self.assertRaises(ValueError):
            mac.run(args)
        self.publish.assert_not_called()
        self.serve.assert_not_called()


class ResponderTests(Offline):
    def setUp(self):
        super().setUp()
        self.now = 100.0
        self.send = Mock()
        self.report = Mock()
        self.factory = self.replace(responder, "SyntheticVoice", Mock())
        self.voice = self.factory.return_value
        self.voice.stats.return_value = {"tx_frames": 21, "rx_frames": 19}
        self.peer = responder.Responder(self.send, PCM, Mock(), clock=lambda: self.now, report=self.report)

    def test_requires_incoming_request_and_caps_session_at_sixty_seconds(self):
        self.peer.event({"type": "ready"})
        self.peer.event({"type": "control", "data": "call"})
        self.peer.event({"type": "connected", "incoming": True})
        self.peer.event({"type": "control", "data": "answer"})
        self.factory.assert_not_called()
        self.send.assert_not_called()
        self.peer.event({"type": "control", "data": "call"})
        self.send.assert_called_once_with("control", "answer")
        self.voice.start.assert_called_once()
        self.assertIs(self.factory.call_args.args[-1], PCM)
        self.now += 59.999
        # Keep both shorter inactivity deadlines fresh to isolate the hard cap.
        self.peer.event({"type": "control", "data": "pong"})
        self.peer.event({"type": "audio", "data": "AA=="})
        self.peer.tick()
        self.assertEqual(self.peer.session.state, "active")
        self.now = 160.0
        self.peer.tick()
        self.assertEqual(self.peer.session.state, "ending")
        self.assertEqual(self.send.call_args_list[-2:], [call("control", "hangup"), call("disconnect", None)])
        self.voice.stop.assert_called_once()
        self.report.assert_called_with("Mac submitted 21 and received 19 frames.")
        self.peer.event({"type": "disconnected"})
        self.assertEqual(self.peer.session.state, "idle")

    def test_inert_helper_times_out(self):
        self.now += 12
        with self.assertRaises(RuntimeError):
            self.peer.tick()
        self.factory.assert_not_called()

    def simulate_window(self, *, eof=False, drift=False):
        transport = Mock(fd=42)
        transport.read.return_value = [{"type": "ready"}]
        if eof:
            transport.read.side_effect = EOFError()
        self.replace(responder, "Transport", Mock(return_value=transport))
        loop = Mock()
        loop.time.side_effect = lambda: self.now
        loop.add_reader.side_effect = lambda _fd, read: read()
        wake = asyncio.Event()
        validate = Mock(side_effect=ValueError("changed route") if drift else None)

        async def sleep(delay):
            if delay == 5:
                await wake.wait()
                wake.clear()
            else:
                self.assertEqual(delay, 0.05)
                self.now += delay
                if self.now >= 105:
                    wake.set()
                await asyncio.sleep(0)

        async def local_check(fn):
            return fn()

        # Keep task scheduling and cancellation real. The descriptor, reader,
        # deadlines, worker dispatch and link checks are entirely synthetic.
        self.replace(responder, "asyncio", SimpleNamespace(
            Event=asyncio.Event, create_task=asyncio.create_task, gather=asyncio.gather,
            get_running_loop=lambda: loop, sleep=sleep, to_thread=local_check))
        window = responder.serve(["fixture"], PCM, 6 if drift else 1, validate)
        try:
            asyncio.run(asyncio.wait_for(window, timeout=2))
        finally:
            loop.remove_reader.assert_called_with(transport.fd)
            transport.close.assert_called_once()
            self.factory.assert_not_called()
            if drift:
                validate.assert_called_once()
            else:
                validate.assert_not_called()

    def test_window_closes_and_cancels_watcher(self):
        self.simulate_window()
        self.assertTrue(101 <= self.now < 101.1)
        self.assertIn("test window has ended", self.stdout.getvalue())

    def test_route_change_terminates_window(self):
        with self.assertRaisesRegex(ValueError, "changed route"):
            self.simulate_window(drift=True)
        self.assertTrue(105 <= self.now < 105.1)

    def test_transport_eof_terminates_window(self):
        with self.assertRaisesRegex(RuntimeError, "connection stopped"):
            self.simulate_window(eof=True)
        self.assertEqual(self.now, 100)


if __name__ == "__main__":
    unittest.main()
