#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Exercise Swift and an ARM64 APK or Linux helper over two isolated loopbacks."""
import base64
from contextlib import ExitStack
from importlib.util import module_from_spec, spec_from_file_location
import os
from pathlib import Path
import queue
import re
import resource
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time

spec = spec_from_file_location("chat_art", Path(__file__).resolve().with_name("run.py"))
art = module_from_spec(spec)
spec.loader.exec_module(art)
check = art.check


class ApplePeer(art.Peer):
    def __init__(self, stack, program, *, voice=False):
        self.command_pipe = True
        self.label = "Swift"
        directory = stack.enter_context(tempfile.TemporaryDirectory())
        self.process = subprocess.Popen(
            [program], cwd=directory, env=dict(PATH=os.defpath, TMPDIR=directory, HOME=directory),
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0)
        stack.callback(self.close)
        self.write(b"start-voice" if voice else b"start")
        check(self.read() == b"ok", "Swift start")
        self.accept_ready(self.expect("ready"))


def write(fd, data):
    while data:
        count = os.write(fd, data)
        check(count > 0, "pipe write")
        data = data[count:]


def read(fd, size):
    result = bytearray()
    while len(result) < size:
        chunk = os.read(fd, size - len(result))
        check(chunk, "pipe closed")
        result.extend(chunk)
    return bytes(result)


def remote(invite, local):
    check(re.fullmatch(rb"mm1\.[A-Za-z0-9_-]{72}", invite), "direct invite")
    raw = base64.urlsafe_b64decode(invite[4:])
    port = int.from_bytes(raw[36:38], "big")
    name = raw[:32].hex()
    check(raw[32:36] == socket.inet_aton("127.0.0.1") and name != local.id and
          port != local.port and min(local.port, port) >= 1024, "distinct test endpoints")
    return name, port


# A zero length synchronizes one step. The final marker stops both pumps.
END = 65535


class Wire:
    """One fixed local UDP peer per side. Never forward to a host from the stream."""
    def __init__(self, rx, tx, sock):
        self.rx, self.tx, self.sock = rx, tx, sock
        self.write_lock = threading.Lock()
        self.done = False
        self.stages = queue.Queue()
        self.markers = 0
        self.counts = [0, 0]
        self.threads = [threading.Thread(target=self.pump, args=(i,), daemon=True)
                        for i in range(2)]
        sock.settimeout(.2)
        for thread in self.threads:
            thread.start()

    def pump(self, direction):
        total = 0
        try:
            while total < 4 * 1024 * 1024 and self.counts[direction] < 4096:
                if direction == 0:
                    if self.done:
                        return
                    try:
                        packet = self.sock.recv(65536)
                    except socket.timeout:
                        continue
                    check(0 < len(packet) <= 65507, "test datagram")
                    with self.write_lock:
                        if self.done:
                            return
                        write(self.tx, len(packet).to_bytes(2, "big") + packet)
                else:
                    size = int.from_bytes(read(self.rx, 2), "big")
                    if size in (0, END):
                        self.markers += 1
                        check(self.markers <= 32, "stage limit")
                        self.stages.put(size)
                        if size == END:
                            return
                        total += 2
                        continue
                    check(size <= 65507, "test frame")
                    packet = read(self.rx, size)
                    check(self.sock.send(packet) == size, "local delivery")
                total += len(packet)
                self.counts[direction] += 1
        except Exception:
            pass
        self.stages.put(-1)

    def barrier(self, marker=0):
        with self.write_lock:
            self.done = marker == END
            write(self.tx, marker.to_bytes(2, "big"))
        check(self.stages.get(timeout=20) == marker, "test link")
        if self.done:
            for thread in self.threads:
                thread.join(timeout=2)
                check(not thread.is_alive(), "wire shutdown")
            check(min(self.counts) > 0 and self.stages.empty(), "two-way traffic")


def private_pipes(rx, tx):
    for fd in (rx, tx):
        mode = os.fstat(fd).st_mode
        check(stat.S_ISFIFO(mode) or stat.S_ISSOCK(mode), "private pipe")


TICKS = 24


def frames(tag, phase, caller):
    """Distinct synthetic patterns for every direction, mute phase and tick."""
    return [base64.b64encode(bytes([tag, phase, int(caller), tick]) +
                            (bytes(range(256)) * 3)[:636]).decode("ascii") for tick in range(TICKS)]


class Audio:
    def __init__(self, peer, other, caller):
        self.peer, self.other, self.caller = peer, other, caller
        self.call = self.last = 0
        ready = peer.expect("voice", state="ready", call=0, muted=False, peer=other)
        self.session = ready.get("session")
        check(type(self.session) is str and re.fullmatch("[a-f0-9]{16}", self.session), "voice session")
        self.seq = -1

    def send(self, action, **fields):
        if action != "call":
            fields["call"] = self.call
        self.peer.send("voice_" + action, session=self.session, **fields)

    def state(self, name, muted=False):
        info = self.peer.expect("voice", state=name, peer=self.other, session=self.session, muted=muted)
        number = info.get("call")
        check(type(number) is int, "integer call number")
        if name in ("dialing", "ringing"):
            check(self.last < number < 2**31 and not self.call, "fresh call")
            self.call = self.last = number
        elif name == "ready":
            self.call = 0
        check(number == self.call, "matching call")

    def begin(self, wire):
        for answer in (False, True):
            if self.caller:
                self.send("call")
                self.state("dialing")
            else:
                self.state("ringing")
                self.send("accept" if answer else "end")
            if answer:
                self.state("active")
            else:
                self.state("ended")
                self.state("ready")
            wire.barrier()

    def receive(self, event, pending):
        seq = event.get("seq")
        check(event.get("type") == "voice_frame" and event.get("session") == self.session
              and type(event.get("call")) is int and event["call"] == self.call
              and type(seq) is int and self.seq < seq < 2**32
              and type(event.get("data")) is str and event["data"] in pending, "unexpected audio")
        self.seq = seq
        pending.remove(event["data"])

    def media(self, wire, tag, phase):
        # The caller keeps submitting a known test pattern during mute. No
        # packet from that phase may reach the other endpoint.
        if self.caller and phase:
            self.send("mute", muted=phase == 1)
            self.state("active", muted=phase == 1)
        outbound = frames(tag, phase, self.caller)
        pending = set() if phase == 1 and not self.caller else set(frames(tag, phase, not self.caller))

        def drain(until):
            while (left := until - time.monotonic()) > 0:
                event = self.peer.poll()
                if event is None:
                    time.sleep(min(left, .004))
                else:
                    self.receive(event, pending)

        wire.barrier()
        start = time.monotonic()
        for tick, data in enumerate(outbound, 1):
            self.send("frame", data=data)
            drain(start + tick * .020)
        drain(time.monotonic() + .28)
        check(len(pending) <= TICKS // 2, "audio loss")
        wire.barrier()

    def end(self):
        if self.caller:
            self.send("end")
        self.state("ended")
        self.state("ready")


def disconnect(peer, voice):
    event = peer.event()
    if voice and event.get("type") == "voice":
        check(event.get("state") == "unavailable" and event.get("session") == voice.session
              and event.get("peer") == voice.other and type(event.get("call")) is int
              and event["call"] == 0 and event.get("muted") is False, "voice stop")
        event = peer.event()
    check(event.get("type") == "disconnected" and event.get("reason") == "ended", "chat end")


def exercise(peer, apple, rx, tx, *, voice=False, linux=False):
    private_pipes(rx, tx)
    header = {(False, False): b"MMT1", (True, False): b"MMV2",
              (False, True): b"LMT1", (True, True): b"LMV2"}[voice, linux]
    write(tx, header + peer.invite.encode("ascii"))
    check(read(rx, 4) == header, "link header")
    invite = read(rx, 76)
    other, port = remote(invite, peer)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.bind(("127.0.0.1", port))
        sock.connect(("127.0.0.1", peer.port))
        wire = Wire(rx, tx, sock)
        wire.barrier()
        for tag, caller in enumerate((apple, not apple, apple)):
            if caller:
                peer.send("connect", invite=invite.decode("ascii"))
                peer.expect("connecting", peer=other)
            else:
                peer.expect("incoming", peer=other)
                peer.send("accept" if tag else "decline", peer=other)
            if not tag:
                peer.expect("disconnected", reason="declined")
            else:
                peer.expect("connected", peer=other)
                audio = Audio(peer, other, caller) if voice else None
                wire.barrier()
                if audio:
                    audio.begin(wire)
                    for phase in range(3):
                        audio.media(wire, tag, phase)
                for send, text in ((caller, "សួស្តី 🌿\n\t\"ឆ្លើយតប\" e\u0301"),
                                   (not caller, "🌏" * 1024)):
                    if send:
                        peer.send("send", tag=tag, text=text)
                        peer.expect("delivered", tag=tag)
                    else:
                        peer.expect("message", peer=other, text=text, tag=tag)
                    wire.barrier()
                if audio:
                    audio.end()
                    wire.barrier()
                if not caller:
                    peer.send("disconnect")
                disconnect(peer, audio)
            wire.barrier()
        wire.barrier(END)
    peer.stop()


def arm_peer(prefix, *, voice, linux):
    private_pipes(0, 1)
    app = art.check_sandbox(prefix)
    with ExitStack() as stack:
        key = art.prepare(stack, app, "cli-test" if linux else "art-test")
        peer = art.Peer(stack, prefix, not linux, voice=voice)
        art.key_check(key)
        exercise(peer, False, 0, 1, voice=voice, linux=linux)


def mac(args, *, voice, linux):
    check(sys.platform == "darwin" and len(args) == 2 and
          all(Path(p).is_absolute() and os.access(p, os.X_OK) for p in args),
          "Mac fixture and private lab launcher")
    with ExitStack() as stack:
        peer = ApplePeer(stack, args[0], voice=voice)
        lab = stack.enter_context(subprocess.Popen([args[1]], stdin=subprocess.PIPE,
                                                   stdout=subprocess.PIPE, bufsize=0))
        try:
            exercise(peer, True, lab.stdout.fileno(), lab.stdin.fileno(), voice=voice, linux=linux)
            check(lab.wait(timeout=12) == 0 and not lab.stdout.read(1), "lab shutdown")
        finally:
            if lab.poll() is None:
                lab.kill()


if __name__ == "__main__":
    os.umask(0o077)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    signal.signal(signal.SIGALRM, art.deadline)
    signal.signal(signal.SIGTERM, art.deadline)
    signal.alarm(75)
    args = sys.argv[1:]
    voice = args[:1] == ["--voice"]
    if voice:
        args = args[1:]
    guest = args[:1] in (["--android"], ["--linux"])
    linux = args[:1] in (["--linux"], ["--linux-peer"])
    try:
        if guest:
            arm_peer(args[1:], voice=voice, linux=linux)
        else:
            mac(args[1:] if linux else args, voice=voice, linux=linux)
    except art.Failure as error:
        sys.exit("FAIL Swift/ART: " + str(error))
    except (Exception, KeyboardInterrupt) as error:
        sys.exit("FAIL Swift/ART: " + type(error).__name__)
    finally:
        signal.alarm(0)
    if not guest:
        target = "ARM Linux" if linux else "APK on ART"
        calls = ", 2 silent calls, mute and resume" if voice else ""
        print(f"PASS Swift ↔ {target}, decline, 2 connections, 4 UTF-8 receipts{calls}, clean stop")
