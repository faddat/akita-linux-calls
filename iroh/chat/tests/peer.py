#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Opt-in Internet peer check with two temporary endpoints on this computer.

n0 sees IPs, temporary IDs, timing and volume. After acceptance, the helpers
share address candidates with one another and may send direct UDP traffic.
Use only your own trusted local helpers. All optional audio is synthetic.
"""

import base64
from contextlib import ExitStack
import os
from pathlib import Path
import re
import resource
import runpy
import signal
import stat
import struct
import subprocess
import sys
import tempfile
from time import monotonic
from types import SimpleNamespace


HERE = Path(__file__).resolve().parent
relay = SimpleNamespace(**runpy.run_path(str(HERE / "relay_voice.py")))
voice = relay.voice
check = voice.check
raw_events = voice.events
ROUTES = ("direct", "relay")


def ready(event, directory):
    voice.verify(event, "ready", profile="peer")
    endpoint, invite, host = event["id"], event["invite"], event["relay"]
    check(
        "addr" not in event
        and re.fullmatch(r"[0-9a-f]{64}", endpoint)
        and re.fullmatch(r"[a-z0-9-]+\.relay\.n0\.iroh\.link", host)
        and re.fullmatch(r"mmp1\.[A-Za-z0-9_-]{66,251}", invite),
        "unexpected peer endpoint",
    )
    raw = base64.urlsafe_b64decode(invite[5:] + "===")
    check(
        base64.urlsafe_b64encode(raw).rstrip(b"=").decode() == invite[5:]
        and raw[:32].hex() == endpoint
        and raw[48:] == f"https://{host}./".encode(),
        "invalid bootstrap invitation",
    )
    key = (directory / "relay-identity").lstat()
    check(
        key.st_mode == stat.S_IFREG | 0o600
        and key.st_uid == os.geteuid()
        and key.st_size == 32
        and key.st_nlink == 1
        and not os.path.lexists(directory / "identity"),
        "unexpected identity storage",
    )
    return endpoint, invite


def qr(invite):
    # The Linux client passes the invite on stdin. No file, camera or GUI.
    chat = runpy.run_path(str(HERE.parent / "linux/chat.py"))
    value = chat["invite_text"](invite, peer=True)
    check(value == invite, "changed QR invitation")
    png = chat["qr_png"](value)
    check(png.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"), "missing QR image")
    width, height = struct.unpack_from(">II", png, 16)
    check(64 <= width == height <= 2048, "invalid QR image size")


class Peer(voice.Peer):
    def __init__(self, stack, binary, audio):
        path = Path(
            stack.enter_context(tempfile.TemporaryDirectory(prefix="mm-peer-"))
        ).resolve()
        self.process = subprocess.Popen(
            [binary, "--stdio"],
            cwd=path,
            bufsize=0,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env={
                "HOME": str(path),
                "TMPDIR": str(path),
                "PATH": os.defpath,
                "RUST_LOG": "off",
                "RUST_BACKTRACE": "0",
            },
        )
        stack.callback(self.close)
        self.pending = bytearray()
        self.session = self.route = None
        self.connected = self.available = False
        self.allowed = ()
        self.sequences = set()
        self.call = self.frames = self.receipts = 0
        options = {"relay_voice": True} if audio else {}
        self.send("start", dir=str(path), profile="peer", **options)
        self.id, self.invite = ready(self.receive("ready", timeout=16), path)

    def path(self, event):
        voice.verify(event, "path", peer=self.other.id)
        route = event["route"]
        check(
            self.connected
            and route in ("checking", *ROUTES)
            and route != self.route
            and (not self.allowed or route in self.allowed),
            "unexpected path transition",
        )
        self.route = route

    def receive(self, kind, timeout=12):
        item = next(events((self,), monotonic() + timeout), None)
        check(item is not None, "event timeout")
        return item[1]


def events(peers, until):
    """Validate interleaved paths even during the synthetic audio exercise."""
    for peer, event in raw_events(peers, until):
        kind = event["type"]
        if kind == "path":
            peer.path(event)
            continue
        if kind == "disconnected":
            peer.connected = False
            peer.route = None
        elif kind == "voice_frame":
            peer.frames += 1
        elif kind == "delivered":
            peer.receipts += 1
        yield peer, event


def quiet(*peers):
    check(next(events(peers, monotonic() + 0.15), None) is None, "unsolicited event")


# relay_voice.py loads a private namespace. Its call() can use the original
# sample matching and mute thresholds while this test handles path changes.
voice.events = events
voice.quiet = quiet


def request(caller, listener):
    caller.send("connect", invite=listener.invite)
    caller.expect("connecting", peer=listener.id)
    listener.expect("incoming", peer=caller.id)
    quiet(caller, listener)


def accept(caller, listener, audio, allowed):
    peers = (caller, listener)
    listener.send("accept", peer=caller.id)
    deadline = monotonic() + 36  # The accepted session can take 32 seconds.
    for peer in peers:
        event = peer.receive("connected", deadline - monotonic())
        voice.verify(event, "connected", peer=peer.other.id)
        peer.connected = True
    if audio:
        for peer in peers:
            peer.control("ready", fresh=True)

    # Drain pending transitions on both pipes. A provisional relay selection
    # must not satisfy --require-direct. Guard the route throughout traffic.
    deadline = monotonic() + 18
    while True:
        selected = all(p.route in allowed for p in peers)
        until = min(deadline, monotonic() + 0.2) if selected else deadline
        item = next(raw_events(peers, until), None)
        if item is None:
            check(selected, "no selected path")
            break
        peer, event = item
        peer.path(event)
        check(monotonic() < deadline, "path deadline")
    for peer in peers:
        peer.allowed = allowed
    direct = sum(p.route == "direct" for p in peers)
    print(f"Selected paths direct={direct} relay={2 - direct}", flush=True)


def exchange(sender, receiver, tag, text):
    sender.send("send", tag=tag, text=text)
    receiver.expect("message", peer=sender.id, text=text, tag=tag)
    sender.expect("delivered", tag=tag)


def exercise(first, second, *, audio, allowed, render):
    with ExitStack() as stack:
        a, b = Peer(stack, first, audio), Peer(stack, second, audio)
        check(a.id != b.id, "identical endpoints")
        a.other, b.other = b, a
        for peer in (a, b):
            if render:
                qr(peer.invite)
            peer.send("connect", invite=peer.invite)
            peer.expect("error", code="self_peer")
            # Keep the bootstrap ID, token and relay. Neither an equivalent
            # relay-only invite nor a LAN prefix should start a connection.
            for prefix in ("mmr1.", "mm1."):
                peer.send("connect", invite=prefix + peer.other.invite[5:])
                peer.expect("error", code="invalid_invite")
        print("Independent peer identities and invite checks passed.", flush=True)

        request(a, b)
        b.send("accept", peer=b.id)
        b.expect("error", code="wrong_peer")
        a.send("send", tag=1, text="pending")
        a.expect("error", code="not_connected")
        b.send("decline", peer=a.id)
        for peer in (b, a):
            peer.expect("disconnected", reason="declined")
        quiet(a, b)
        print("Decline without a connected session or path event passed.", flush=True)

        for index, (caller, listener) in enumerate(((a, b), (b, a))):
            request(caller, listener)
            accept(caller, listener, audio, allowed)
            exchange(caller, listener, 1, "សួស្តី 🌿\nHello!")
            exchange(listener, caller, 1, "ទទួលបានហើយ 🌏\nReceived!")
            exchange(caller, listener, 2, "🌏" * 1024)
            exchange(listener, caller, 2, "🌿" * 1024)
            if audio:
                if index == 0:
                    voice.ring(caller, listener)
                    quiet(a, b)
                    listener.voice("end")
                    voice.ended(caller, listener)
                # Different tags give each call distinct synthetic samples.
                relay.call(caller, listener, index + 3)
            quiet(a, b)
            a.allowed = b.allowed = ()
            voice.disconnect(listener, caller)
            print(f"Completed peer sessions={index + 1}", flush=True)

        a.stop()
        b.stop()
        check(a.receipts == b.receipts == (6 if audio else 4), "receipt count")
        print(f"Receipts={a.receipts + b.receipts} audio frames={a.frames + b.frames}")


def main(argv=None):
    parser = relay.Parser(prog="peer.py", description=__doc__, allow_abbrev=False)
    parser.add_argument("binary", type=Path, help="Trusted local mm-chat helper")
    parser.add_argument("--second", type=Path, help="Second helper, defaults to binary")
    parser.add_argument(
        "--use-public-relays",
        required=True,
        action="store_true",
        help="Permit public n0 relays and, after acceptance, direct path checks",
    )
    parser.add_argument(
        "--voice", action="store_true", help="Enable synthetic voice on both helpers"
    )
    parser.add_argument(
        "--qr", action="store_true", help="Render both invites with Linux qrencode"
    )
    options = parser.add_mutually_exclusive_group()
    for route in ROUTES:
        options.add_argument(
            f"--require-{route}",
            dest="route",
            action="store_const",
            const=route,
            help=f"Require the {route} path on both helpers during test traffic",
        )
    args = parser.parse_args(argv)
    try:
        first, second = (
            p.resolve(strict=True) for p in (args.binary, args.second or args.binary)
        )
        check(
            all(p.is_file() and os.access(p, os.X_OK) for p in (first, second)),
            "helper",
        )
        os.umask(0o077)
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        signal.signal(signal.SIGALRM, voice.deadline)
        signal.signal(signal.SIGTERM, voice.deadline)
        signal.alarm(210)
        try:
            allowed = (args.route,) if args.route else ROUTES
            exercise(first, second, audio=args.voice, allowed=allowed, render=args.qr)
        finally:
            signal.alarm(0)
    except (Exception, KeyboardInterrupt):
        print("FAIL Internet peer check.", file=sys.stderr)
        return 1
    print("PASS Internet peer check.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
