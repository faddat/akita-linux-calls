#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Test trusted mm-chat helpers on loopback using synthetic bytes and no audio devices."""

import argparse
import base64
from contextlib import ExitStack
import json
import os
from pathlib import Path
import re
import resource
import select
import signal
import subprocess
import sys
import tempfile
from time import monotonic, sleep


LOOPBACK = "127.0.0.1"
LIMIT = 32768
TICKS = 24
TEXT = "សួស្តី 🌿\nHello!"


class Failure(Exception):
    """Only fixed descriptions may reach stderr."""


def check(condition, description):
    if not condition:
        raise Failure(description)


def deadline(*_):
    raise Failure("overall deadline exceeded")


def verify(event, kind, **fields):
    check(isinstance(event, dict) and event.get("type") == kind, f"expected {kind}")
    for key, value in fields.items():
        check(type(event.get(key)) is type(value) and event[key] == value,
              f"unexpected {kind} {key}")


def events(peers, until):
    """Multiplex both unbuffered pipes without blocking on an incomplete line."""
    while True:
        for peer in peers:
            while b"\n" in peer.pending:
                line, _, peer.pending = peer.pending.partition(b"\n")
                yield peer, json.loads(line.decode("utf-8"))
        remaining = until - monotonic()
        if remaining <= 0:
            return
        for peer in select.select(peers, [], [], remaining)[0]:
            check(len(peer.pending) <= LIMIT, "oversized event")
            chunk = os.read(peer.fileno(), LIMIT + 1 - len(peer.pending))
            check(chunk, "unexpected end of stream")
            peer.pending.extend(chunk)


def quiet(a, b):
    check(next(events((a, b), monotonic() + 0.12), None) is None, "unsolicited event")


class Peer:
    def __init__(self, stack, binary, voice):
        path = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="mm-voice-"))).resolve()
        self.process = subprocess.Popen(
            [binary, "--stdio"], cwd=path, bufsize=0, stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            env={"HOME": str(path), "TMPDIR": str(path), "PATH": os.defpath,
                 "RUST_LOG": "off", "RUST_BACKTRACE": "0"},
        )
        stack.callback(self.close)
        self.pending = bytearray()
        self.session = None
        self.available = False
        self.call = 0
        self.sequences = set()
        self.send("start", dir=str(path), bind=LOOPBACK, port=0, **({"voice": True} if voice else {}))
        ready = self.expect("ready")
        self.id, self.invite = ready["id"], ready["invite"]
        check(re.fullmatch(r"mm1\.[A-Za-z0-9_-]{72}", self.invite), "invalid direct invite")
        raw = base64.urlsafe_b64decode(self.invite[4:])
        self.port = int.from_bytes(raw[36:38], "big")
        check(raw[:32].hex() == self.id and raw[32:36] == bytes((127, 0, 0, 1))
              and self.port and ready["addr"] == f"{LOOPBACK}:{self.port}"
              and "relay" not in ready, "unsafe invite destination")

    def fileno(self):
        return self.process.stdout.fileno()

    def close(self):
        if self.process.poll() is None:
            self.process.kill()
        self.process.wait(timeout=3)
        self.process.stdin.close()
        self.process.stdout.close()

    def send(self, kind, **fields):
        data = json.dumps(dict(type=kind, **fields), ensure_ascii=False).encode() + b"\n"
        while data:
            count = self.process.stdin.write(data)
            check(count, "command pipe closed")
            data = data[count:]

    def receive(self, kind, timeout=10):
        item = next(events((self,), monotonic() + timeout), None)
        check(item is not None, f"timeout awaiting {kind}")
        return item[1]

    def expect(self, kind, **fields):
        event = self.receive(kind)
        verify(event, kind, **fields)
        return event

    def control(self, state, *, fresh=False, muted=False, timeout=10):
        event = self.receive(state, timeout)
        verify(event, "voice", state=state, muted=muted, peer=self.other.id)
        if fresh:
            session = event["session"]
            check(re.fullmatch(r"[0-9a-f]{16}", session) and self.session != session,
                  "invalid or reused session")
            self.session = session
        if state in ("ready", "unavailable"):
            self.call = 0
            self.available = state == "ready"
        elif state in ("dialing", "ringing"):
            number = event["call"]
            check(type(number) is int and 0 < number < 2**31, "invalid call number")
            self.call = number
            self.sequences.clear()
        verify(event, "voice", session=self.session, call=self.call)

    def voice(self, action, **fields):
        fields.setdefault("session", self.session)
        if action != "call":
            fields.setdefault("call", self.call)
        self.send("voice_" + action, **fields)

    def stop(self):
        self.send("stop")
        self.expect("stopped")
        check(self.process.wait(timeout=4) == 0, "unclean shutdown")
        check(not self.pending and not self.process.stdout.read(1), "extra output after shutdown")


def connect(a, b):
    check(a.id != b.id and a.port != b.port, "endpoints must be distinct")
    a.other, b.other = b, a
    a.send("connect", invite=b.invite)
    a.expect("connecting", peer=b.id)
    b.expect("incoming", peer=a.id)
    quiet(a, b)
    b.send("accept", peer=a.id)
    b.expect("connected", peer=a.id)
    a.expect("connected", peer=b.id)


def disconnect(a, b):
    a.send("disconnect")
    for peer in (a, b):
        event = peer.receive("disconnected")
        # Chat disconnect alone terminates audio. A final voice event is optional.
        if peer.available and event.get("type") == "voice":
            state = event["state"]
            check(state == "unavailable" or (state == "ended" and peer.call),
                  "unexpected state on disconnect")
            verify(event, "voice", session=peer.session, peer=peer.other.id, muted=False,
                   call=peer.call if state == "ended" else 0)
            event = peer.receive("disconnected")
        verify(event, "disconnected", reason="ended")
    quiet(a, b)


def chat(a, b, tag):
    a.send("send", text=TEXT, tag=tag)
    b.expect("message", peer=a.id, text=TEXT, tag=tag)
    a.expect("delivered", tag=tag)


def ring(a, b):
    a.voice("call")
    a.control("dialing")
    b.control("ringing")


def answer(a, b):
    b.voice("accept")
    b.control("active")
    a.control("active")


def ended(a, b, timeout=10):
    for peer in (a, b):
        peer.control("ended", timeout=timeout)
        peer.control("ready")


def frame(phase, side, tick):
    # All byte values, embedded zeros and distinct direction, phase and frame.
    raw = bytes((phase, side, tick, 0)) + (bytes(range(256)) * 3)[:636]
    return base64.b64encode(raw).decode("ascii")


def media(a, b, phase, *, muted=False):
    """Pace synthetic datagrams, checking reliable text while both pipes are busy."""
    peers = (a, b)
    pending = {peer: set() for peer in peers}
    texts = {peer: set() for peer in peers}

    def drain(until, *, await_text=False):
        for receiver, event in events(peers, until):
            kind = event["type"]
            if kind in texts[receiver]:
                if kind == "message":
                    verify(event, "message", peer=receiver.other.id, text=TEXT, tag=phase)
                else:
                    verify(event, "delivered", tag=phase)
                texts[receiver].remove(kind)
                if await_text and not any(texts.values()):
                    return
                continue
            verify(event, "voice_frame", session=receiver.session, call=receiver.call)
            seq = event["seq"]
            check(type(seq) is int and seq >= 0 and seq not in receiver.sequences,
                  "invalid or duplicate sequence")
            receiver.sequences.add(seq)
            # Comparing the canonical encoding checks all 640 bytes and padding.
            check(event["data"] in pending[receiver], "corrupt, duplicate or unexpected audio")
            pending[receiver].remove(event["data"])

    start = monotonic()
    for tick in range(TICKS):
        for side, sender in enumerate(peers):
            payload = frame(phase, side, tick)
            # An adversarial probe verifies that the core enforces local mute.
            if not (muted and sender is a):
                pending[sender.other].add(payload)
            sender.voice("frame", data=payload)
            if tick == 5 + side * 6:
                sender.send("send", text=TEXT, tag=phase)
                texts[sender].add("delivered")
                texts[sender.other].add("message")
        drain(start + (tick + 1) * 0.020)
    drain(monotonic() + 0.2)
    if any(texts.values()):
        # QUIC may retransmit text independently of datagram loss.
        drain(monotonic() + 4, await_text=True)
    for receiver in peers:
        check(not texts[receiver], "missing interleaved text or delivery")
        # At least two thirds of each expected direction must arrive on loopback.
        check(len(pending[receiver]) <= TICKS // 3, "excessive audio loss")


def exercise(first, second, timeout):
    with ExitStack() as stack:
        a, b = Peer(stack, first, True), Peer(stack, second, True)
        connect(a, b)
        for peer in (a, b):
            peer.control("ready", fresh=True)
        ring(a, b)
        declined = b.call
        quiet(a, b)
        b.voice("end")
        ended(a, b)
        chat(a, b, 1)

        ring(a, b)
        check(b.call != declined, "reused call number")
        b.voice("accept", call=declined)
        quiet(a, b)
        answer(a, b)
        b.voice("end", call=declined)
        b.voice("mute", call=declined, muted=True)
        b.voice("frame", call=declined, data=frame(0, 0, 0))
        media(a, b, 2)
        a.voice("mute", muted=True)
        a.control("active", muted=True)
        media(a, b, 3, muted=True)
        a.voice("mute", muted=False)
        a.control("active")
        media(a, b, 4)
        a.voice("end")
        ended(a, b)
        chat(b, a, 5)

        if timeout:
            start = monotonic()
            ring(b, a)
            ended(a, b, timeout=30)
            check(24 <= monotonic() - start <= 32, "unexpected no-answer interval")
            chat(a, b, 6)

        old = a.session
        disconnect(a, b)
        connect(b, a)
        for peer in (a, b):
            peer.control("ready", fresh=True)
        a.voice("call", session=old)
        quiet(a, b)
        ring(b, a)
        a.voice("accept", session=old)
        quiet(a, b)
        answer(b, a)
        a.voice("frame", session=old, data=frame(0, 1, 0))
        a.voice("end", session=old)
        media(a, b, 7)
        disconnect(b, a)  # An active call must not keep chat alive.
        a.stop()
        b.stop()


def blocked_reader(first, second):
    """An unresponsive frontend must not hold an active call indefinitely."""
    with ExitStack() as stack:
        a, b = Peer(stack, first, True), Peer(stack, second, True)
        connect(a, b)
        for peer in (a, b):
            peer.control("ready", fresh=True)
        ring(a, b)
        answer(a, b)
        # Keep b's stdout open but deliberately do not drain it. Eight
        # seconds allows for a 64 KiB pipe plus the two-second watchdog.
        start = monotonic()
        tick = 0
        while b.process.poll() is None and monotonic() - start < 8:
            a.voice("frame", data=frame(7, 0, tick % 256))
            tick += 1
            sleep(max(0, start + tick * .020 - monotonic()))
        check(b.process.poll() == 1 and a.process.poll() is None,
              "blocked voice output did not fail closed")
        check(monotonic() - start >= 1.9 and b.process.stdout.read(1),
              "blocked reader test stopped before filling its pipe")


def blocked_relay_start(binary):
    """Use an invalid empty directory to fail before binding or contacting a relay."""
    command = b'{"type":"start","dir":"","profile":"relay","relay_voice":true}\n'
    with ExitStack() as stack:
        path = stack.enter_context(tempfile.TemporaryDirectory(prefix="mm-voice-"))
        read, write = os.pipe()
        stack.callback(os.close, read)
        stack.callback(os.close, write)
        os.set_blocking(write, False)
        filled = 0
        for block in (bytes(4096), bytes(1)):
            while filled <= 1 << 20:
                try:
                    filled += os.write(write, block)
                except BlockingIOError:
                    break
        check(0 < filled <= 1 << 20, "unexpected pipe size")
        os.set_blocking(write, True)
        process = stack.enter_context(subprocess.Popen(
            [binary, "--stdio"], stdin=subprocess.PIPE, stdout=write, stderr=subprocess.DEVNULL,
            cwd=path, env={"HOME": path, "TMPDIR": path, "PATH": os.defpath, "RUST_LOG": "off"},
        ))
        start = monotonic()
        try:
            process.communicate(command, timeout=6)
        finally:
            if process.poll() is None:
                process.kill()
        check(process.returncode == 1 and monotonic() - start >= 1.9,
              "blocked relay helper did not stop at its output deadline")


def fallback(binary, plain, reverse):
    with ExitStack() as stack:
        a, b = Peer(stack, binary, True), Peer(stack, plain, False)
        if reverse:
            connect(b, a)
        else:
            connect(a, b)
        a.control("unavailable", fresh=True)
        a.voice("call")
        chat(a, b, 1)
        chat(b, a, 1)
        disconnect(a, b)
        a.stop()
        b.stop()


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("binary", type=Path, help="Voice-enabled mm-chat helper")
    parser.add_argument("other", nargs="?", type=Path, help="Second voice helper, defaults to binary")
    parser.add_argument("--legacy", type=Path, help="Also pair with a trusted text-only build")
    parser.add_argument("--timeout", action="store_true", help="Include the 25-second no-answer test")
    parser.add_argument("--blocked-reader", action="store_true", help="Pause a voice consumer until its pipe fills")
    args = parser.parse_args()
    os.umask(0o077)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    signal.signal(signal.SIGALRM, deadline)
    signal.alarm(120)
    try:
        first = args.binary.resolve(strict=True)
        second = (args.other or args.binary).resolve(strict=True)
        exercise(first, second, args.timeout)
        if args.blocked_reader:
            blocked_reader(first, second)
            blocked_relay_start(first)
            print("PASS blocked local and relay voice output closes the helper")
        fallback(first, second, False)
        if args.legacy:
            fallback(second, args.legacy.resolve(strict=True), True)
            fallback(first, args.legacy.resolve(strict=True), False)
    except Failure as exc:
        print(f"FAIL loopback voice ({exc})", file=sys.stderr)
        return 1
    except (Exception, KeyboardInterrupt) as exc:
        print(f"FAIL loopback voice ({type(exc).__name__})", file=sys.stderr)
        return 1
    finally:
        signal.alarm(0)
    print("PASS loopback voice, consent, mute, synthetic frames, chat, reconnect and fallback")
    return 0


if __name__ == "__main__":
    sys.exit(main())
