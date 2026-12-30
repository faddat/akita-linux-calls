#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Optional offline experiment. Interrupt UDP during a single accepted chat."""

import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, chdir
import os
from pathlib import Path
import resource
import runpy
import signal
import subprocess
import sys
import tempfile
from time import monotonic
from types import SimpleNamespace


SCRIPT = Path(__file__).resolve()
lab = SimpleNamespace(**runpy.run_path(str(SCRIPT.with_name("run.py"))))
peer = lab.peer
DELAYS = ("30", "55", "75")


class Failed(Exception):
    """Only fixed experiment descriptions may reach stderr."""


def enter():
    # run.py re-execs its own filename. Only duplicate the outer launch here.
    lab.require(sys.platform == "linux" and os.getuid() == os.geteuid())
    if os.getuid() != 0:
        lab.require("MM_LAB_PARENT" not in os.environ)
        command = [
            "unshare",
            "--user",
            "--map-root-user",
            "--net",
            "--",
            sys.executable,
            "-IB",
            str(SCRIPT),
            *sys.argv[1:],
        ]
        env = {**lab.ENV, "MM_LAB_PARENT": os.readlink("/proc/self/ns/net")}
        os.execvpe("unshare", command, env)
        raise Failed("namespace setup")
    lab.isolated()


def restore_udp():
    lab.isolated()
    for version in ("-4", "-6"):
        lab.ip(version, "rule", "add", "priority", "0", "lookup", "local")
        lab.ip(version, "rule", "del", "priority", "1", "ipproto", "udp", "prohibit")
        lab.ip(version, "rule", "del", "priority", "1000", "lookup", "local")
    lab.udp(False)


def delay_loopback(delay_ms):
    lab.require(delay_ms in DELAYS)
    lab.isolated()
    try:
        subprocess.run(
            [
                "tc",
                "qdisc",
                "add",
                "dev",
                "lo",
                "root",
                "netem",
                "delay",
                delay_ms + "ms",
            ],
            env=lab.ENV,
            check=True,
            timeout=4,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError):
        raise Failed("could not apply loopback delay with tc netem") from None
    print(f"Loopback delay_ms={delay_ms}", flush=True)


class Audio:
    """One synthetic direction. The first IMA sample is carried losslessly."""

    def __init__(self, side):
        self.side = side
        self.sent = []
        self.received = [0, 0, 0]  # direct, in transition, relay
        self.last_seq = -1
        self.last_marker = self.previous = 0
        self.last_time = None
        self.max_interval = 0
        self.max_gap = self.late = 0

    def samples(self, marker):
        frame = peer.relay.samples(marker, self.side, 0, 0)
        frame[0] = -marker if self.side else marker
        return frame

    def packet(self, phase):
        lab.require(len(self.sent) < 2048)
        self.sent.append((monotonic(), phase))
        pcm = peer.relay.PCM.pack(*self.samples(len(self.sent)))
        return base64.b64encode(pcm).decode("ascii")

    def receive(self, seq, data):
        now = monotonic()
        decoded = peer.relay.PCM.unpack(base64.b64decode(data, validate=True))
        marker = -decoded[0] if self.side else decoded[0]
        if not (
            type(seq) is int
            and self.last_seq < seq < 2**32
            and self.last_marker < marker <= len(self.sent)
            and peer.relay.similar(self.samples(marker), decoded)
        ):
            raise Failed("unexpected synthetic audio")
        self.last_seq, self.last_marker = seq, marker
        sent, phase = self.sent[marker - 1]
        if now - sent > peer.relay.MAX_DELAY:
            self.late += 1
            return
        if self.last_time is not None:
            self.max_interval = max(self.max_interval, now - self.last_time)
            self.max_gap = max(self.max_gap, marker - self.previous - 1)
        self.last_time, self.previous = now, marker
        self.received[phase] += 1

    def sustained(self, phase):
        if self.received[phase] < 25 or monotonic() - self.last_time > 0.5:
            raise Failed("insufficient fresh audio in one direction")

    def report(self):
        direct, changing, relay = self.received
        tail = round((monotonic() - self.last_time) * 1000) if self.last_time else 0
        print(
            f"Audio direction={self.side + 1} sent={len(self.sent)} direct={direct} "
            f"changing={changing} relay={relay} late={self.late} "
            f"max_interval_ms={round(self.max_interval * 1000)} max_skipped={self.max_gap} "
            f"since_last_ms={tail} trailing_frames={len(self.sent) - self.previous}",
            flush=True,
        )


def label(value, choices):
    return next((name for name in choices if value == name), "unknown")


class HeldCall:
    def __init__(self, a, b):
        self.peers = (a, b)
        self.inbound = {b: Audio(0), a: Audio(1)}
        self.phase = 0
        self.reported = False
        self.blocked = None
        lab.voice.ring(a, b)
        lab.require(a.call == b.call)
        peer.quiet(a, b)
        lab.voice.answer(a, b)
        self.started = self.tick = monotonic()
        try:
            self.pump(1.2)
            for stream in self.inbound.values():
                stream.sustained(0)
        except BaseException:
            self.report()
            raise

    def report(self):
        if self.reported:
            return
        self.reported = True
        now = monotonic()
        changed = round((now - self.blocked) * 1000) if self.blocked else 0
        direct = sum(p.route == "direct" for p in self.peers)
        relay = sum(p.route == "relay" for p in self.peers)
        print(
            f"Call elapsed_ms={round((now - self.started) * 1000)} "
            f"since_block_start_ms={changed} direct={direct} relay={relay}",
            flush=True,
        )
        for stream in self.inbound.values():
            stream.report()

    def event(self, until):
        # Continue both media streams during route changes and text probes.
        while (now := monotonic()) < until:
            if self.phase is not None and now >= self.tick:
                for p in self.peers:
                    p.voice("frame", data=self.inbound[p.other].packet(self.phase))
                self.tick = max(now + 0.010, self.tick + 0.020)
            stop = until if self.phase is None else min(self.tick, until)
            item = next(peer.raw_events(self.peers, stop), None)
            if item is None:
                continue
            p, event = item
            if event["type"] == "voice":
                state = label(
                    event.get("state"), ("ended", "unavailable", "ready", "active")
                )
                reason = label(
                    event.get("reason"),
                    (
                        "timeout",
                        "lost",
                        "peer",
                        "local",
                        "duration",
                        "rate",
                        "unsupported",
                        "protocol",
                        "event_queue_full",
                        "crossed",
                    ),
                )
                raise Failed(
                    f"early voice state side={self.peers.index(p) + 1} state={state} reason={reason}"
                )
            if event["type"] != "voice_frame":
                return item
            lab.voice.verify(event, "voice_frame", session=p.session, call=p.call)
            self.inbound[p].receive(event["seq"], event["data"])
        return None

    def pump(self, seconds):
        until = monotonic() + seconds
        while (item := self.event(until)) is not None:
            p, event = item
            if event["type"] != "path":
                raise Failed("unexpected chat event during audio")
            p.path(event)

    def interrupt(self):
        self.phase = 1
        self.blocked = monotonic()
        # Blocking on each ip command here would create an artificial gap.
        with ThreadPoolExecutor(max_workers=1) as pool:
            policy = pool.submit(lab.prohibit_udp)
            while not policy.done():
                self.pump(0.02)
            policy.result()

    def recover(self):
        self.phase = 2
        self.pump(2.5)
        self.report()
        for stream in self.inbound.values():
            stream.sustained(2)
        # Keep the call active but stop the synthetic source before checking
        # the relay byte counters for text. Drain any trailing voice frames.
        self.phase = None
        self.pump(peer.relay.MAX_DELAY)


def transition(a, b, *, tag, target, held=None):
    """Send probes on both existing streams and drain both pipes concurrently."""
    peers = (a, b)
    before = "direct" if target == "relay" else "relay"
    lab.require(all(p.connected and p.route == before for p in peers))
    a.allowed = b.allowed = ()
    if held is not None:
        held.interrupt()
    texts = {a: "សួស្តី 🌿", b: "Received 🌏"}
    pending = {(p, kind) for p in peers for kind in ("message", "delivered")}
    start = monotonic()
    deadline = start + (27 if target == "relay" else 20)
    for p in peers:
        p.send("send", text=texts[p], tag=tag)
    while True:
        selected = all(p.route == target for p in peers)
        done = selected and not pending
        until = min(deadline, monotonic() + 0.25) if done else deadline
        item = held.event(until) if held else next(peer.raw_events(peers, until), None)
        if item is None:
            break
        p, event = item
        kind = event["type"]
        if kind == "path":
            p.path(event)
        elif kind == "disconnected":
            raise Failed("chat disconnected during the route change")
        elif kind in ("connecting", "incoming", "connected"):
            raise Failed("unexpected new connection")
        elif (p, kind) in pending:
            if kind == "message":
                lab.voice.verify(
                    event, kind, tag=tag, text=texts[p.other], peer=p.other.id
                )
            else:
                lab.voice.verify(event, kind, tag=tag)
                p.receipts += 1
            pending.remove((p, kind))
        else:
            raise Failed("unexpected or duplicate event during the route change")
        if monotonic() >= deadline:
            raise Failed("route-change deadline")

    if pending:
        raise Failed("missing message or receipt during the route change")
    if target == "relay" and not selected:
        raise Failed("probes delivered without two selected relay paths")
    if not all(p.route in peer.ROUTES for p in peers):
        raise Failed("unresolved path after the route change")
    a.allowed = b.allowed = (target,) if selected else peer.ROUTES
    direct = sum(p.route == "direct" for p in peers)
    elapsed = round((monotonic() - start) * 1000)
    print(
        f"Probe receipts=2 direct={direct} relay={2 - direct} elapsed_ms={elapsed}",
        flush=True,
    )


def continuous(gate, a, b, original):
    gate.confirm(a, b)
    current = lab.metrics()
    for counter in ("accepts", "disconnects"):
        if current[counter] != original[counter]:
            raise Failed("relay registration changed during chat")
    return current


def exercise(stack, helper, relay, restore, audio, delay_ms=None):
    print("Starting private relay and helpers.", flush=True)
    lab.fixture.certificates()
    gate = lab.serve(stack, relay)
    gate.begin("bootstrap")
    a, b = lab.Local(stack, helper, audio=audio), lab.Local(stack, helper, audio=audio)
    a.other, b.other = b, a
    gate.confirm(a, b, finish=True)
    peer.request(a, b)
    gate.confirm(a, b)
    gate.begin("upgrade")
    peer.accept(a, b, audio, ("direct",))
    original = lab.clients(4)
    peer.exchange(a, b, 1, "Direct one")
    peer.exchange(b, a, 1, "Direct two")
    peer.quiet(a, b)
    continuous(gate, a, b, original)

    if delay_ms is not None:
        delay_loopback(delay_ms)
    held = HeldCall(a, b) if audio else None
    print("Direct receipts=2. Prohibiting IPv4 and IPv6 UDP.", flush=True)
    if held is None:
        lab.prohibit_udp()
    try:
        transition(a, b, tag=2, target="relay", held=held)
        if held:
            held.recover()
    finally:
        if held:
            held.report()
    # Only count traffic after both endpoints report the selected relay.
    before = continuous(gate, a, b, original)
    peer.exchange(a, b, 3, "🌿" * 1024)
    peer.exchange(b, a, 3, "🌏" * 1024)
    peer.quiet(a, b)
    after = continuous(gate, a, b, original)
    for counter in ("bytes_recv", "bytes_sent"):
        if after[counter] - before[counter] < 8192:
            raise Failed("insufficient relay traffic after the route change")
    lab.udp(True)
    print("Relay receipts=2. Verified relay byte counts.", flush=True)
    if held:
        b.voice("end")
        lab.voice.ended(b, a)
        peer.quiet(a, b)
        continuous(gate, a, b, original)
        print(
            "Active call recovered audio and receipts, then ended at both peers.",
            flush=True,
        )

    if restore:
        print(
            "Restoring UDP and observing the same chat for up to 20 seconds.",
            flush=True,
        )
        restore_udp()
        transition(a, b, tag=4, target="direct")
        peer.exchange(a, b, 5, "After restoration")
        peer.exchange(b, a, 5, "Still connected")
        peer.quiet(a, b)
        continuous(gate, a, b, original)
        print("Post-restoration receipts=2.", flush=True)

    lab.require(a.receipts == b.receipts == (5 if restore else 3))
    a.allowed = b.allowed = ()
    lab.voice.disconnect(a, b)
    lab.clients(2)
    gate.confirm(a, b, finish=True)
    a.stop()
    b.stop()
    lab.clients(0)
    gate.confirm(a, b)


class Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(
            2,
            "Usage: handover.py /absolute/mm-chat-peer-lab /absolute/iroh-relay "
            "[--voice] [--restore] [--delay-ms 30|55|75]\n",
        )


def arguments(argv=None):
    parser = Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("helper", type=Path)
    parser.add_argument("relay", type=Path)
    parser.add_argument(
        "--voice", action="store_true", help="Hold a synthetic call across UDP loss"
    )
    parser.add_argument(
        "--restore", action="store_true", help="Observe recovery after re-enabling UDP"
    )
    parser.add_argument(
        "--delay-ms",
        choices=DELAYS,
        help="Delay all namespace loopback traffic after direct setup using tc netem",
    )
    return parser.parse_args(argv)


def main():
    args = arguments()
    try:
        for path in (args.helper, args.relay):
            lab.require(path.is_absolute() and path.resolve(strict=True) == path)
            lab.require(path.is_file() and os.access(path, os.X_OK))
        lab.require(args.helper.name == "mm-chat-peer-lab")
        enter()
        os.umask(0o077)
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        signal.signal(signal.SIGALRM, lab.voice.deadline)
        signal.signal(signal.SIGTERM, lab.voice.deadline)
        signal.alarm(170)
        lab.ip("link", "set", "dev", "lo", "up")
        lab.udp(False)
        with (
            tempfile.TemporaryDirectory(prefix="peer-route-") as tmp,
            chdir(tmp),
            ExitStack() as stack,
        ):
            exercise(
                stack, args.helper, args.relay, args.restore, args.voice, args.delay_ms
            )
    except Failed as failure:
        print(f"FAIL offline handover ({failure}).", file=sys.stderr)
        return 1
    except (Exception, KeyboardInterrupt):
        print("FAIL offline handover.", file=sys.stderr)
        return 1
    finally:
        signal.alarm(0)
    print("PASS direct to relay within one chat session.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
