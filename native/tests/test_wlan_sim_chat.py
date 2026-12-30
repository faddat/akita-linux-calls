# SPDX-License-Identifier: GPL-2.0-only
"""Synthetic stdio transcripts only. Never enter a namespace or start a peer."""
from contextlib import ExitStack
import base64
import io
import json
from pathlib import Path
import socket
import struct
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, Mock, call, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from compact.wlan.sim.guest import conversation as chat, peer  # noqa: E402


AP = "10.77.8.1"
IP = "10.77.8.20"
HELLO = "សួស្តី 🌿\nHello!"
LIMIT = "🌏" * 1024
MARKERS = ["IROH_TWO_PEERS", "DECLINED", "WPA2_CHAT_IN", "WPA2_CHAT_OUT"]


def ready(address, byte, port=3333):
    name = bytes([byte]) * 32
    raw = name + socket.inet_aton(address) + struct.pack("!H", port) + bytes(16)
    invite = "mm1." + base64.urlsafe_b64encode(raw).decode()
    return dict(type="ready", id=name.hex(), invite=invite, addr=f"{address}:{port}")


def transcript(station):
    first = ready(IP, 1) if station else ready(AP, 2)
    other = ready(AP, 2) if station else ready(IP, 1)
    incoming = dict(type="incoming", peer=other["id"])
    connecting = dict(type="connecting", peer=other["id"])
    events = [first, connecting if station else incoming, dict(type="disconnected", reason="declined")]
    for tag in (1, 2):
        caller = (tag == 2) == station
        events += [connecting if caller else incoming, dict(type="connected", peer=other["id"])]
        delivery = dict(type="delivered", tag=tag)
        message = dict(type="message", peer=other["id"], tag=tag, text=LIMIT if caller else HELLO)
        events += [delivery, message] if caller else [message, delivery]
        events.append(dict(type="disconnected", reason="ended"))
    return events + [dict(type="stopped")]


class Stream:
    def __init__(self, events, width=73):
        self.width = width
        self.output = bytearray()
        self.input = io.BytesIO(b"".join(json.dumps(e).encode() + b"\n" for e in events))

    def fileno(self):
        return 42

    def write(self, data):
        self.output.extend(data[:self.width])
        return min(len(data), self.width)

    def read(self, size):
        return self.input.read(min(size, self.width))

    def commands(self):
        return [json.loads(line) for line in self.output.splitlines()]


class Fixture(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        temp = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.files = {
            "/proc/device-tree/compatible": Mock(read_bytes=lambda: b"linux,dummy-virt\0"),
            "/proc/cmdline": Mock(read_text=lambda: "ro wlab.virtual=1"),
            "/sys/module/mac80211_hwsim": Mock(is_dir=lambda: True),
        }
        self.os = Mock(defpath="/bin")
        self.os.getuid.return_value = self.os.geteuid.return_value = 1000
        self.os.getgid.return_value = self.os.getegid.return_value = 1000
        self.socket = MagicMock(inet_ntoa=socket.inet_ntoa)
        self.interfaces("lo", "wlp1s0", "hwsim0")
        self.sock = self.socket.socket.return_value.__enter__.return_value
        self.sock.getsockopt.return_value = struct.pack("3i", 9, 1000, 1000)
        for module in (chat, peer):
            stack.enter_context(patch.multiple(module, os=self.os, socket=self.socket,
                                               sys=Mock(platform="linux"), Path=self.files.__getitem__))
        stack.enter_context(patch.multiple(chat, STATION=temp / "station", ACCESS_POINT=temp / "ap",
                                           subprocess=MagicMock(), select=Mock(), time=Mock()))
        stack.enter_context(patch.object(peer, "SOCKET_PATH", Mock()))
        chat.time.monotonic.return_value = 0
        chat.select.select.side_effect = lambda r, w, x, timeout: (r, w, x)
        self.local = chat.subprocess.Popen.return_value.__enter__.return_value
        self.local.wait.return_value = self.local.poll.return_value = 0
        self.markers = []

    def interfaces(self, *names):
        self.socket.if_nameindex.return_value = list(enumerate(names, 1))

    def exchange(self, events=None, width=73):
        self.local.stdin = self.local.stdout = Stream(events or transcript(True), width)
        remote = Stream(transcript(False), width)
        self.sock.makefile.return_value.__enter__.return_value = remote
        chat.exercise(IP, self.markers.append)
        return self.local.stdin.commands(), remote.commands()

    def android(self, first=b"ok"):
        self.files["/proc/cmdline"].read_text = lambda: "wlab.virtual=1 wlab.art=1"
        self.local.stdin = self.local.stdout = Stream(transcript(True))
        # The APK replies once per command. A poll may initially be empty.
        # Stop returns "ok" and EOF. There is no CLI-style stopped event.
        events = [json.dumps(event).encode() for event in transcript(False)[:-1]]
        replies = [
            first, b"empty", events[0], b"ok", events[1], b"ok", events[2],
            b"ok", events[3], events[4], b"ok", *events[5:8],
            events[8], b"ok", events[9], events[10], b"ok", events[11],
            b"ok", events[12], b"ok",
        ]
        remote = Stream([], width=41)
        remote.input = io.BytesIO(b"\n".join(replies) + b"\n")
        self.sock.makefile.return_value.__enter__.return_value = remote
        chat.exercise(IP, self.markers.append)
        return remote.output.splitlines()

    def test_android_bridge_uses_one_request_per_response(self):
        requests = self.android()
        self.assertEqual(self.markers, MARKERS[:1] + ["ART_BRIDGE"] + MARKERS[1:])
        self.assertTrue(requests[0].startswith(b"start "))
        self.assertEqual(json.loads(requests[0][6:])["bind"], AP)
        self.assertEqual(requests[1:4], [b"poll", b"poll", b"bounds"])
        commands = [json.loads(r[8:]) for r in requests if r.startswith(b"command ")]
        self.assertEqual([c["type"] for c in commands],
                         ["decline", "connect", "send", "accept", "send", "disconnect"])
        self.assertEqual(commands[1]["invite"], ready(IP, 1)["invite"])
        self.assertEqual([c["text"] for c in commands if c["type"] == "send"], [HELLO, LIMIT])
        self.assertEqual(requests[-1], b"stop")
        self.assertFalse(chat.ACCESS_POINT.exists())

    def test_android_cannot_acknowledge_with_a_cli_event(self):
        with self.assertRaises(ValueError):
            self.android(first=json.dumps(ready(AP, 2)).encode())
        self.assertEqual(self.markers, [])
        self.assertFalse(chat.ACCESS_POINT.exists())
        self.assertFalse(chat.STATION.exists())

    def test_empty_art_polls_share_one_deadline(self):
        fixture = chat.AndroidEndpoint.__new__(chat.AndroidEndpoint)
        fixture.rx = fixture.tx = Stream([])
        fixture.rx.input = io.BytesIO(b"empty\nempty\n")
        fixture.pending = bytearray()
        chat.time.monotonic.side_effect = [0, 0, 13]
        with self.assertRaises(ValueError):
            fixture.event(12)
        self.assertEqual(fixture.tx.output, b"poll\n")

    def test_invalid_android_selection_rejected_before_any_socket(self):
        for marker in ("wlab.art=0", "wlab.art=1 wlab.art=1", "wlab.art=other"):
            self.files["/proc/cmdline"].read_text = lambda: "wlab.virtual=1 " + marker
            with self.assertRaises(ValueError):
                chat.check_station(IP)
            with self.assertRaises(ValueError):
                self.ap_peer(1000)
        self.socket.socket.assert_not_called()
        self.os.execve.assert_not_called()

    def test_android_runtime_also_drops_privileges_before_exec(self):
        self.files["/proc/cmdline"].read_text = lambda: "wlab.virtual=1 wlab.art=1"
        cmd = ["/apex/com.android.art/bin/dalvikvm64", "fixture"]
        env = {"ANDROID_ROOT": "/system"}
        with patch.object(peer, "enter_runtime", return_value=(cmd, env)) as enter:
            self.ap_peer(1000)
            enter.assert_called_once_with()
        self.os.assert_has_calls([call.setgroups([]), call.setgid(1000), call.setuid(1000)])
        self.os.execve.assert_called_once_with(cmd[0], cmd, env)

    def test_two_private_peers_and_both_directions(self):
        local, remote = self.exchange()
        self.assertEqual(self.markers, MARKERS)
        self.socket.socket.assert_called_once_with(self.socket.AF_UNIX, self.socket.SOCK_STREAM)
        self.sock.connect.assert_called_once_with("/run/wlab-peer/fixture.sock")
        self.assertEqual(chat.subprocess.Popen.call_args.args[0], ["/usr/local/bin/mm-chat", "--stdio"])
        self.assertEqual([c["type"] for c in local],
                         "start connect accept send disconnect connect send stop".split())
        self.assertEqual([c["type"] for c in remote],
                         "start decline connect send accept send disconnect stop".split())
        for commands, here, there, texts in ((local, IP, ready(AP, 2), [LIMIT, HELLO]),
                                              (remote, AP, ready(IP, 1), [HELLO, LIMIT])):
            self.assertEqual(commands[0]["bind"], here)
            self.assertEqual(commands[0]["port"], 0)
            self.assertFalse(Path(commands[0]["dir"]).exists())
            for c in commands:
                if c["type"] == "connect":
                    self.assertEqual(c["invite"], there["invite"])
            self.assertEqual([c for c in commands if c["type"] == "send"],
                             [dict(type="send", tag=i, text=text) for i, text in enumerate(texts, 1)])
        self.local.kill.assert_not_called()

    def test_wrong_invite_identity_address_or_relay_never_connects(self):
        for event in (ready(AP, 1), ready(IP, 1, 443), ready(IP, 2),
                      dict(ready(IP, 1), relay="invalid"), dict(ready(IP, 1), invite="mm1.invalid"),
                      dict(ready(IP, 1), id="00" * 32), dict(ready(IP, 1), addr=AP + ":3333")):
            with self.subTest(), self.assertRaises(ValueError):
                self.exchange([event])
            self.assertEqual(self.markers, [])
            self.assertFalse(chat.STATION.exists())

    def test_corrupt_delivery_rejected_and_child_reaped(self):
        self.local.poll.return_value = None
        events = transcript(True)
        next(e for e in events if e["type"] == "delivered")["tag"] = True
        with self.assertRaises(ValueError):
            self.exchange(events)
        self.assertEqual(self.markers, MARKERS[:2])
        self.local.kill.assert_called_once()
        self.assertFalse(chat.STATION.exists() or chat.ACCESS_POINT.exists())

    def test_preexisting_directory_is_never_reused_or_removed(self):
        chat.STATION.mkdir(mode=0o700)
        marker = chat.STATION / "identity"
        marker.write_bytes(b"fixture")
        with self.assertRaises(FileExistsError):
            self.exchange()
        self.assertEqual(self.local.stdin.commands(), [])
        self.assertEqual(marker.read_bytes(), b"fixture")

    def test_oversize_missing_or_trailing_messages_rejected(self):
        for events in ([dict(type="ready", padding="x" * 32768)], transcript(True)[:-1],
                       transcript(True) + [dict(type="stopped")]):
            with self.subTest(), self.assertRaises(ValueError):
                self.exchange(events, width=65536)

    def test_partial_reads_and_writes_do_not_restart_deadline(self):
        for times, width in (([0, 0, 13], 1), ([0, 0, 0, 1, 13], 180)):
            chat.time.monotonic.side_effect = times
            with self.assertRaises(ValueError):
                self.exchange(width=width)
        chat.time.monotonic.side_effect = None
        chat.select.select.side_effect = lambda *_: ([], [], [])
        with self.assertRaises(ValueError):
            self.exchange()

    def test_only_narrow_lease_pool_and_station_user(self):
        chat.check_station("10.77.8.30")
        for bad in (AP, "10.77.8.19", "10.77.8.31", "10.77.8.255", "127.0.0.1", "chat.test"):
            with self.assertRaises(ValueError):
                chat.exercise(bad, self.markers.append)
        self.os.getuid.return_value = 0
        with self.assertRaises(ValueError):
            self.exchange()
        self.socket.socket.assert_not_called()

    def test_no_socket_outside_exact_guest_and_namespace(self):
        for ap in (False, True):
            names = ["ap0", "lo"] if ap else ["hwsim0", "lo", "wlp1s0"]
            self.os.getuid.return_value = self.os.geteuid.return_value = 0 if ap else 1000
            run = peer.main if ap else self.exchange
            for invalid in (names + ["eth0"], names[1:], ["ap0", "lo"] if not ap else ["lo", "wlp1s0"]):
                self.interfaces(*invalid)
                with self.assertRaises(ValueError):
                    run()
            self.interfaces(*names)
            for cmd in ("", "wlab.virtual=10", "wlab.virtual=1 wlab.virtual=0"):
                with patch.object(self.files["/proc/cmdline"], "read_text", return_value=cmd), \
                        self.assertRaises(ValueError):
                    run()
            with patch.object(self.files["/proc/device-tree/compatible"], "read_bytes",
                              return_value=b"other\0"), self.assertRaises(ValueError):
                run()
            with patch.object(self.files["/sys/module/mac80211_hwsim"], "is_dir",
                              return_value=False), self.assertRaises(ValueError):
                run()
            with patch.object(peer if ap else chat, "sys", Mock(platform="darwin")), \
                    self.assertRaises(ValueError):
                run()
        self.socket.socket.assert_not_called()
        self.os.setuid.assert_not_called()

    def ap_peer(self, uid):
        self.interfaces("lo", "ap0")
        self.os.getuid.side_effect = self.os.geteuid.side_effect = [0, 1000]
        conn = MagicMock()
        self.sock.accept.return_value = (conn, None)
        conn.getsockopt.return_value = struct.pack("3i", 10, uid, 1000)
        conn.fileno.return_value = 11
        peer.main()

    def test_uid_checked_both_ways_before_start(self):
        self.sock.getsockopt.return_value = struct.pack("3i", 10, 0, 1000)
        with self.assertRaises(ValueError):
            self.exchange()
        chat.subprocess.Popen.assert_not_called()
        with self.assertRaises(ValueError):
            self.ap_peer(0)
        self.os.dup2.assert_not_called()
        self.os.execve.assert_not_called()
        peer.SOCKET_PATH.unlink.assert_called_once()

    def test_ap_drops_privileges_and_serves_once(self):
        self.ap_peer(1000)
        self.os.assert_has_calls([call.umask(0o077), call.setgroups([]), call.setgid(1000),
                                  call.setuid(1000)])
        self.sock.listen.assert_called_once_with(1)
        self.sock.accept.assert_called_once()
        self.os.dup2.assert_has_calls([call(11, 0), call(11, 1)])
        peer.SOCKET_PATH.unlink.assert_called_once()
        self.os.execve.assert_called_once_with("/usr/local/bin/mm-chat", ["mm-chat", "--stdio"],
                                               {"HOME": "/run/wlab-peer", "PATH": "/bin"})

    def test_failed_privilege_drop_never_binds(self):
        self.os.getegid.return_value = 0
        with self.assertRaises(ValueError):
            self.ap_peer(1000)
        self.socket.socket.assert_not_called()
        self.os.execve.assert_not_called()


if __name__ == "__main__":
    unittest.main()
