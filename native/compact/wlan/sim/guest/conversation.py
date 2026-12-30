# SPDX-License-Identifier: GPL-2.0-only
"""Run a fixed direct-chat exchange between the two software radios."""
import base64
from contextlib import ExitStack
import json
import os
from pathlib import Path
import re
import select
import socket
import struct
import subprocess
import sys
import time


STATION = Path("/run/user/1000/station")
ACCESS_POINT = Path("/run/wlab-peer/access-point")
LEASES = frozenset(f"10.77.8.{index}" for index in range(20, 31))
MAX_LINE = 32768
FRAMES = 24
PERIOD = .020


def require(ok):
    if not ok:
        raise ValueError("chat check")


def check_station(ip):
    require(sys.platform == "linux" and ip in LEASES)
    require(os.getuid() == os.geteuid() == os.getgid() == os.getegid() == 1000)
    require(Path("/proc/device-tree/compatible").read_bytes() == b"linux,dummy-virt\0")
    flags = Path("/proc/cmdline").read_text().split()
    require([f for f in flags if f.startswith("wlab.virtual=")] == ["wlab.virtual=1"])
    require(Path("/sys/module/mac80211_hwsim").is_dir())
    require(sorted(name for _, name in socket.if_nameindex()) == ["hwsim0", "lo", "wlp1s0"])
    runtime = [f for f in flags if f.startswith("wlab.art=")]
    require(runtime in ([], ["wlab.art=1"]))
    voice = [f for f in flags if f.partition("=")[0] == "wlab.voice"]
    require(voice in ([], ["wlab.voice=1"]))
    return bool(runtime), bool(voice)


def verify(info, kind, **kw):
    require(info["type"] == kind)
    for key, value in kw.items():
        require(type(info[key]) is type(value) and info[key] == value)
    return info


def wait(stream, deadline, *, writing=False):
    remaining = deadline - time.monotonic()
    require(remaining > 0)
    readers, writers = ([], [stream]) if writing else ([stream], [])
    ready, writable, _ = select.select(readers, writers, [], remaining)
    require(writable if writing else ready)


class Endpoint:
    """Unbuffered stdio or a Unix stream carrying the AP's stdio."""

    def __init__(self, rx, tx, path, address, *, cleanup=None, voice=False):
        self.rx, self.tx = rx, tx
        self.voice = voice
        self.session = None
        self.pending = bytearray()
        os.set_blocking(rx.fileno(), False)
        os.set_blocking(tx.fileno(), False)
        path.mkdir(mode=0o700)
        if cleanup is not None:
            # Only clear private paths created by this run, after closing the peers.
            cleanup.callback(path.rmdir)
            cleanup.callback((path / "identity").unlink, missing_ok=True)
        self.send("start", dir=str(path), bind=address, port=0, **({"voice": True} if voice else {}))
        info = self.expect("ready")
        self.name, self.invite = info["id"], info["invite"]
        require(re.fullmatch(r"mm1\.[a-zA-Z0-9_-]{72}", self.invite))
        data = base64.urlsafe_b64decode(self.invite[4:])
        port = int.from_bytes(data[36:38], "big")
        require(port > 1023 and data[:32].hex() == self.name)
        require(socket.inet_ntoa(data[32:36]) == address)
        require(info["addr"] == f"{address}:{port}" and "relay" not in info)

    def write(self, packet, deadline):
        packet += b"\n"
        require(len(packet) <= MAX_LINE + 1)
        while packet:
            wait(self.tx, deadline, writing=True)
            count = self.tx.write(packet)
            require(count)
            packet = packet[count:]

    def read(self, deadline):
        # A partial event must not extend the deadline or consume the next event.
        while b"\n" not in self.pending:
            require(len(self.pending) <= MAX_LINE)
            wait(self.rx, deadline)
            chunk = self.rx.read(MAX_LINE + 1 - len(self.pending))
            require(chunk)
            self.pending.extend(chunk)
        line, _, self.pending = self.pending.partition(b"\n")
        return bytes(line)

    def send(self, kind, *, deadline=None, **kw):
        packet = json.dumps(dict(type=kind, **kw), ensure_ascii=False).encode()
        self.write(packet, deadline if deadline is not None else time.monotonic() + 12)

    def poll(self, deadline):
        if b"\n" in self.pending or select.select([self.rx], [], [], 0)[0]:
            return self.read(deadline)
        return None

    def event(self, deadline):
        return self.read(deadline)

    def expect(self, kind, *, deadline=None, **kw):
        raw = self.event(deadline if deadline is not None else time.monotonic() + 12)
        return verify(json.loads(raw.decode("utf-8")), kind, **kw)

    def disconnected(self, peer, reason):
        deadline = time.monotonic() + 12
        info = json.loads(self.event(deadline).decode("utf-8"))
        # The idle voice stream can close just before the chat stream.
        if self.voice and reason == "ended" and info["type"] == "voice":
            verify(info, "voice", state="unavailable", peer=peer.name, session=self.session,
                   call=0, muted=False)
            info = json.loads(self.event(deadline).decode("utf-8"))
        verify(info, "disconnected", reason=reason)

    def stop(self):
        self.send("stop")
        self.expect("stopped")

    def expect_eof(self):
        require(not self.pending)
        wait(self.rx, time.monotonic() + 4)
        require(self.rx.read(1) == b"")


class AndroidEndpoint(Endpoint):
    """Private request/response protocol of the ART JavaPeer test class."""

    def request(self, packet, deadline):
        self.write(packet, deadline)
        return self.read(deadline)

    def confirm(self, packet, deadline=None):
        require(self.request(packet, deadline if deadline is not None else time.monotonic() + 12) == b"ok")

    def send(self, kind, *, deadline=None, **kw):
        prefix = b"start " if kind == "start" else b"command "
        self.confirm(prefix + json.dumps(dict(type=kind, **kw), ensure_ascii=False).encode(), deadline)

    def poll(self, deadline):
        reply = self.request(b"poll", deadline)
        return None if reply == b"empty" else reply

    def event(self, deadline):
        while True:
            reply = self.poll(deadline)
            if reply is not None:
                return reply
            time.sleep(.05)

    def stop(self):
        self.confirm(b"stop")


class Call:
    """One endpoint's local handles for this authenticated chat only."""

    def __init__(self, endpoint, peer, deadline):
        self.endpoint, self.peer, self.deadline = endpoint, peer, deadline
        ready = endpoint.expect("voice", deadline=deadline, state="ready", peer=peer.name,
                                call=0, muted=False)
        session = ready["session"]
        require(re.fullmatch("[0-9a-f]{16}", session) and session != endpoint.session)
        endpoint.session = session
        self.number = 0
        self.seq = -1

    def send(self, action, **kw):
        if action != "call":
            kw["call"] = self.number
        self.endpoint.send("voice_" + action, deadline=self.deadline, session=self.endpoint.session, **kw)

    def state(self, state, *, muted=False):
        event = self.endpoint.expect("voice", deadline=self.deadline, peer=self.peer.name,
                                     session=self.endpoint.session, state=state, muted=muted)
        number = event["call"]
        require(type(number) is int)
        if state in ("dialing", "ringing"):
            require(0 < number < 2**31 and number != self.number)
            self.number = number
        else:
            require(number == (0 if state == "ready" else self.number))

    def drain(self, pending):
        while (raw := self.endpoint.poll(self.deadline)) is not None:
            event = verify(json.loads(raw.decode("utf-8")), "voice_frame",
                           session=self.endpoint.session, call=self.number)
            require(type(event["seq"]) is int and event["seq"] > self.seq)
            self.seq = event["seq"]
            # Exact padded Base64 equality covers all 640 synthetic PCM bytes.
            require(event["data"] in pending)
            pending.remove(event["data"])


def media(caller, listener, tag, phase):
    pending = (set(), set())
    tick = time.monotonic()
    for index in range(FRAMES + 10):  # Allow 200 ms for the final jitter buffer.
        require(time.monotonic() < caller.deadline)
        if index < FRAMES:
            for side, sender in enumerate((caller, listener)):
                raw = bytes((tag, phase, side, index)) + (bytes(range(256)) * 3)[:636]
                data = base64.b64encode(raw).decode("ascii")
                # Submit synthetic probes while muted. Any leak must fail.
                if phase != 1 or sender is listener:
                    pending[1 - side].add(data)
                sender.send("frame", data=data)
        caller.drain(pending[0])
        listener.drain(pending[1])
        # A delayed tick must not cause a burst of stale submissions.
        now = time.monotonic()
        tick = max(tick + PERIOD, now)
        time.sleep(tick - now)
    require(all(len(missing) <= FRAMES // 2 for missing in pending))


def voice_test(a, b, tag):
    # Both endpoints and all phases share one deadline per chat direction.
    deadline = time.monotonic() + 9.5
    caller, listener = Call(a, b, deadline), Call(b, a, deadline)
    for accept in (False, True):
        caller.send("call")
        caller.state("dialing")
        listener.state("ringing")
        if accept:
            listener.send("accept")
            listener.state("active")
            caller.state("active")
            media(caller, listener, tag, 0)
            caller.send("mute", muted=True)
            caller.state("active", muted=True)
            media(caller, listener, tag, 1)
            caller.send("mute", muted=False)
            caller.state("active")
            media(caller, listener, tag, 2)
            caller.send("end")
        else:
            listener.send("end")
        for call in (caller, listener):
            call.state("ended")
            call.state("ready")
    require(time.monotonic() <= deadline)


def pair(a, b, tag):
    a.send("connect", invite=b.invite)
    a.expect("connecting", peer=b.name)
    b.expect("incoming", peer=a.name)
    if tag:
        b.send("accept", peer=a.name)
        b.expect("connected", peer=a.name)
        a.expect("connected", peer=b.name)
        if a.voice:
            voice_test(a, b, tag)
        for sender, receiver, message in ((a, b, "សួស្តី 🌿\nHello!"), (b, a, "🌏" * 1024)):
            sender.send("send", tag=tag, text=message)
            receiver.expect("message", peer=sender.name, tag=tag, text=message)
            sender.expect("delivered", tag=tag)
        b.send("disconnect")
    else:
        b.send("decline", peer=a.name)
    for endpoint, peer in ((a, b), (b, a)):
        endpoint.disconnected(peer, "ended" if tag else "declined")


def exercise(ip, status):
    android, voice = check_station(ip)
    with ExitStack() as cleanup, socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(4)
        sock.connect("/run/wlab-peer/fixture.sock")
        creds = sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
        require(struct.unpack("3i", creds)[1] == 1000)
        sock.setblocking(False)
        with sock.makefile("rwb", buffering=0) as remote, subprocess.Popen(
            ["/usr/local/bin/mm-chat", "--stdio"], stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0,
            env={"HOME": str(STATION.parent), "PATH": os.defpath},
        ) as local:
            try:
                a = Endpoint(local.stdout, local.stdin, STATION, ip, cleanup=cleanup, voice=voice)
                remote_type = AndroidEndpoint if android else Endpoint
                b = remote_type(remote, remote, ACCESS_POINT, "10.77.8.1", cleanup=cleanup, voice=voice)
                require(a.name != b.name)
                status("IROH_TWO_PEERS")
                if android:
                    b.confirm(b"bounds")
                    status("ART_BRIDGE")
                pair(a, b, 0)
                status("DECLINED")
                pair(b, a, 1)
                if voice:
                    status("WPA2_VOICE_IN")
                status("WPA2_CHAT_IN")
                pair(a, b, 2)
                if voice:
                    status("WPA2_VOICE_OUT")
                status("WPA2_CHAT_OUT")
                for endpoint in (b, a):
                    endpoint.stop()
                require(local.wait(timeout=4) == 0)
                b.expect_eof()
                a.expect_eof()
            finally:
                if local.poll() is None:
                    local.kill()
