#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Opt-in live relay check. n0 sees IPs, temporary endpoint IDs, timing and volume.

Use only trusted local helpers. Synthetic frames never reach an audio device.
"""

import argparse
import base64
from contextlib import ExitStack
import math
import os
from pathlib import Path
import random
import re
import resource
import runpy
import signal
import struct
import subprocess
import sys
import tempfile
from time import monotonic
from types import SimpleNamespace


# Avoid importing another project's "voice" module from sys.path.
voice = SimpleNamespace(**runpy.run_path(str(Path(__file__).with_name("voice.py"))))
check = voice.check
PCM = struct.Struct("<320h")
TICKS = 34  # 3 phases of 680 ms each.
MAX_DELAY = 0.75


def ready(event):
    voice.verify(event, "ready", profile="relay")
    endpoint, invite, host = event["id"], event["invite"], event["relay"]
    check("addr" not in event and re.fullmatch(r"[0-9a-f]{64}", endpoint)
          and re.fullmatch(r"[a-z0-9-]+\.relay\.n0\.iroh\.link", host)
          and re.fullmatch(r"mmr1\.[A-Za-z0-9_-]{66,251}", invite),
          "unexpected relay endpoint")
    raw = base64.urlsafe_b64decode(invite[5:] + "===")
    check(raw[:32].hex() == endpoint and raw[48:] == f"https://{host}./".encode(),
          "relay invitation mismatch")
    return endpoint, invite


class RelayPeer(voice.Peer):
    def __init__(self, stack, binary, path, *, audio):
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
        self.send("start", dir=str(path), profile="relay", **({"relay_voice": True} if audio else {}))
        self.id, self.invite = ready(self.receive("ready", timeout=16))


def connect(a, b):
    check(a.id != b.id, "identical endpoints")
    a.other, b.other = b, a
    a.send("connect", invite=b.invite)
    a.expect("connecting", peer=b.id)
    b.expect("incoming", peer=a.id)
    voice.quiet(a, b)
    b.send("accept", peer=a.id)
    b.expect("connected", peer=a.id)
    a.expect("connected", peer=b.id)


def samples(tag, side, phase, tick):
    """Low-pass filtered noise. Every 20 ms frame has its own fingerprint."""
    rng = random.Random(((tag * 2 + side) * 3 + phase) * TICKS + tick)
    value = 0
    frame = []
    for _ in range(320):
        value = (3 * value + rng.randrange(-12000, 12001)) // 4
        frame.append(value)
    return frame


def similar(a, b):
    # Normalized cross-correlation with a gain check. Silence cannot match.
    x = sum(i*i for i in a)
    y = sum(i*i for i in b)
    return (0 < x / 2 <= y <= x * 2
            and sum(i*j for i, j in zip(a, b)) >= 0.90 * math.sqrt(x*y))


class Stream:
    """Match in playback order, tolerating loss before or after sequence allocation."""

    def __init__(self):
        self.last = -1
        self.pending = []
        self.received = [0, 0, 0]

    def packet(self, tag, side, phase, tick):
        frame = samples(tag, side, phase, tick)
        # Send local mute probes but never count them as allowed output.
        if not (side == 0 and phase == 1):
            self.pending.append((monotonic(), phase, frame))
        return base64.b64encode(PCM.pack(*frame)).decode("ascii")

    def accept(self, seq, data):
        check(type(seq) is int and self.last < seq < 2**32, "invalid playback sequence")
        decoded = PCM.unpack(base64.b64decode(data, validate=True))
        now = monotonic()
        for index, (sent, phase, original) in enumerate(self.pending):
            if similar(original, decoded):
                check(now - sent <= MAX_DELAY, "late audio")
                self.last = seq
                self.received[phase] += 1
                del self.pending[:index+1]
                return
        raise voice.Failure("unexpected audio or mute leak")

    def verify(self, muted):
        for phase, count in enumerate(self.received):
            if muted and phase == 1:
                check(count == 0, "mute leak")
            else:
                check(count >= TICKS // 2, "excessive audio loss")


def call(a, b, tag):
    voice.ring(a, b)
    check(a.call == b.call, "call number mismatch")
    voice.quiet(a, b)
    voice.answer(a, b)
    peers = (a, b)
    inbound = {p: Stream() for p in peers}
    texts = {p: set() for p in peers}

    def drain(until, *, mute_ack=None):
        for p, event in voice.events(peers, until):
            kind = event["type"]
            if p is a and mute_ack is not None and kind == "voice":
                voice.verify(event, "voice", state="active", peer=b.id,
                             call=a.call, session=a.session, muted=mute_ack)
                return
            if kind in texts[p]:
                if kind == "message":
                    voice.verify(event, "message", peer=p.other.id, text=voice.TEXT, tag=tag)
                else:
                    voice.verify(event, "delivered", tag=tag)
                texts[p].remove(kind)
                continue
            voice.verify(event, "voice_frame", session=p.session, call=p.call)
            inbound[p].accept(event["seq"], event["data"])
        check(mute_ack is None, "missing local mute acknowledgement")

    for phase in range(3):
        if phase:
            a.voice("mute", muted=phase == 1)
            # Delayed pre-mute packets may still be valid. Keep both readers live.
            drain(monotonic() + 1, mute_ack=phase == 1)
        start = monotonic()
        for tick in range(TICKS):
            for side, p in enumerate(peers):
                data = inbound[p.other].packet(tag, side, phase, tick)
                p.voice("frame", data=data)
                if phase == 1 and tick == 4 + 6*side:
                    p.send("send", text=voice.TEXT, tag=tag)
                    texts[p].add("delivered")
                    texts[p.other].add("message")
            drain(start + (tick + 1) * .020)
    drain(monotonic() + MAX_DELAY)
    check(not any(texts.values()), "missing text or delivery")
    inbound[a].verify(muted=False)
    inbound[b].verify(muted=True)
    a.voice("end")
    voice.ended(a, b)


def exercise(first, second, fallback):
    with ExitStack() as stack:
        def scratch():
            return Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="mm-relay-voice-"))).resolve()

        left, right = scratch(), scratch()
        a = RelayPeer(stack, first, left, audio=True)
        if fallback:
            plain = RelayPeer(stack, second, right, audio=False)
            connect(a, plain)
            a.control("unavailable", fresh=True)
            a.voice("call")
            voice.chat(a, plain, 1)
            voice.chat(plain, a, 1)
            voice.disconnect(a, plain)
            plain.stop()
        b = RelayPeer(stack, second, right, audio=True)
        connect(a, b)
        for peer in (a, b):
            peer.control("ready", fresh=True)
        call(a, b, 1)
        call(b, a, 2)
        voice.chat(a, b, 3)
        voice.disconnect(a, b)
        a.stop()
        b.stop()


class Parser(argparse.ArgumentParser):
    def error(self, message):
        # argparse normally echoes unrecognized arguments.
        self.print_usage(sys.stderr)
        self.exit(2, "Provide trusted helpers and explicitly opt in to public relays.\n")


def main(argv=None):
    parser = Parser(prog="relay_voice.py", description=__doc__, allow_abbrev=False)
    parser.add_argument("binary", type=Path, help="Path to a trusted voice-enabled mm-chat helper")
    parser.add_argument("--second", type=Path, help="Other trusted helper, defaults to binary")
    parser.add_argument("--use-public-relays", action="store_true", required=True,
                        help="Allow n0 to see IPs, endpoint IDs and traffic metadata")
    parser.add_argument("--with-text-fallback", action="store_true",
                        help="Also check a peer with relay voice disabled")
    args = parser.parse_args(argv)
    try:
        first, second = (p.resolve(strict=True) for p in (args.binary, args.second or args.binary))
        check(all(p.is_file() and os.access(p, os.X_OK) for p in (first, second)), "invalid helper")
        os.umask(0o077)
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        signal.signal(signal.SIGALRM, voice.deadline)
        signal.alarm(120)
        try:
            exercise(first, second, args.with_text_fallback)
        finally:
            signal.alarm(0)
    except voice.Failure as exc:
        print(f"FAIL relay voice ({exc})", file=sys.stderr)
        return 1
    except (Exception, KeyboardInterrupt) as exc:
        print(f"FAIL relay voice ({type(exc).__name__})", file=sys.stderr)
        return 1
    print("PASS relay voice, mute, resume, two-way text delivery, return call and shutdown")
    return 0


if __name__ == "__main__":
    sys.exit(main())
