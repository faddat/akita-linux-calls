#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Two direct Iroh calls using synthetic 8 kHz PCM supplied over private pipes."""

import argparse
import base64
from contextlib import contextmanager
import ctypes
import ipaddress
import json
import os
from pathlib import Path
import re
import resource
from select import select
import signal
import stat
import subprocess
import sys
import tempfile
from time import monotonic, sleep
from types import ModuleType

FRAMES = 500
FRAME_BYTES = 320
PERIOD = 0.020
PCM_BYTES = FRAMES * FRAME_BYTES
PUBLIC = re.compile("[0-9a-f]{64}")
CONFIG_LIMIT = 216 * 1024


class ProbeError(Exception):
    """A fixed diagnostic token. Never include identities or payloads."""


def require(condition, token):
    if not condition:
        raise ProbeError(token)


def trusted(path, executable=False):
    require(path.is_absolute(), "untrusted_path")
    info = path.lstat()
    require(
        stat.S_ISREG(info.st_mode)
        and info.st_uid in (0, os.geteuid())
        and not info.st_mode & 0o6022
        and info.st_size > 0,
        "untrusted_file",
    )
    if executable:
        require(os.access(path, os.X_OK), "helper_not_executable")
    else:
        require(path.name == "voice.py" and info.st_size <= 1024 * 1024, "bad_module")


def codec(path):
    # Execute only the supplied, trusted module. Do not search sys.path or
    # reuse a .pyc from another build. Never start Voice or any PCM stream.
    trusted(path)
    voice = ModuleType("akita_probe_voice")
    exec(compile(path.read_bytes(), str(path), "exec"), vars(voice))
    require(
        voice._RATE == 8000
        and voice._SAMPLES == 160
        and ctypes.sizeof(voice._Frame) == FRAME_BYTES
        and voice._HEADER.format == "!BI"
        and voice._VERSION == 1
        and voice._MAX_PACKET == 512,
        "bad_codec",
    )
    voice._opus()
    return voice


def unique_object(pairs):
    result = dict(pairs)
    require(len(pairs) == len(result), "duplicate_field")
    return result


def record(line):
    obj = json.loads(line.decode("ascii"), object_pairs_hook=unique_object)
    require(isinstance(obj, dict), "bad_message")
    return obj


def decode64(text):
    require(isinstance(text, str), "bad_base64")
    data = base64.b64decode(text, validate=True)
    require(base64.b64encode(data).decode("ascii") == text, "bad_base64")
    return data


def configuration(line, own, first_dials, loopback):
    cfg = record(line)
    require(
        set(cfg) == {"peer", "source", "target", "input"}
        and all(isinstance(v, str) for v in cfg.values()),
        "bad_config",
    )
    peer = cfg["peer"]
    require(PUBLIC.fullmatch(peer) and peer != own, "bad_peer")
    local, remote = (ipaddress.IPv4Address(cfg[k]) for k in ("source", "target"))
    if loopback:
        require(str(local) == str(remote) == "127.0.0.1", "bad_loopback")
        ports = (17771, 17772) if first_dials else (17772, 17771)
    else:
        require(
            local != remote
            and local.is_link_local
            and remote.is_link_local
            and all(ip.packed[2] not in (0, 255) for ip in (local, remote)),
            "bad_link",
        )
        ports = 7777, 7777
    pcm = decode64(cfg["input"])
    require(len(pcm) == PCM_BYTES, "bad_pcm")
    return peer, f"{local}:{ports[0]}", f"{remote}:{ports[1]}", pcm


class Channel:
    """Bounded line I/O. Preserve coalesced messages and cap waits in both directions."""

    def __init__(self, reader, writer):
        self.reader, self.writer = reader.fileno(), writer.fileno()
        self.pending = bytearray()
        for fd in (self.reader, self.writer):
            mode = os.fstat(fd).st_mode
            require(stat.S_ISFIFO(mode) or stat.S_ISSOCK(mode), "pipes_required")
            os.set_blocking(fd, False)

    def line(self, until, limit=1024, optional=False):
        while True:
            end = self.pending.find(b"\n")
            if end >= 0:
                require(end <= limit, "line_too_long")
                line = bytes(self.pending[:end])
                del self.pending[: end + 1]
                return line
            require(len(self.pending) <= limit, "line_too_long")
            wait = until - monotonic()
            if wait <= 0 or not select([self.reader], [], [], wait)[0]:
                if optional:
                    return None
                raise TimeoutError
            try:
                data = os.read(self.reader, min(65536, limit + 1 - len(self.pending)))
            except BlockingIOError:
                continue
            require(data, "unexpected_eof")
            self.pending.extend(data)

    def send(self, **message):
        data = memoryview(json.dumps(message, separators=(",", ":")).encode() + b"\n")
        until = monotonic() + 5
        while data:
            wait = until - monotonic()
            if wait <= 0 or not select([], [self.writer], [], wait)[1]:
                raise TimeoutError
            try:
                n = os.write(self.writer, data)
            except BlockingIOError:
                continue
            require(n, "write_failed")
            data = data[n:]

    def expect(self, kind, **fields):
        event = record(self.line(monotonic() + 12))
        require(
            event == {"type": kind, **fields}
            and ("incoming" not in event or type(event["incoming"]) is bool),
            "unexpected_transport_event",
        )


class Reception:
    def __init__(self, voice):
        self.voice = voice
        self.packets = {}
        self.times = []

    def add(self, event, now):
        require(
            set(event) == {"type", "data"} and event["type"] == "audio", "bad_media"
        )
        raw = decode64(event["data"])
        header = self.voice._HEADER
        require(header.size < len(raw) <= 512, "bad_packet_size")
        version, seq = header.unpack_from(raw)
        require(
            version == 1 and seq < FRAMES and seq not in self.packets, "bad_sequence"
        )
        payload = raw[header.size :]
        require(
            self.voice._opus().opus_packet_get_nb_samples(payload, len(payload), 8000)
            == 160,
            "bad_opus_duration",
        )
        self.packets[seq] = payload
        self.times.append(now)

    def result(self):
        require(len(self.times) >= 2, "insufficient_media")
        with self.voice._decoder() as decode:
            pcm = b"".join(bytes(decode(self.packets.get(i))) for i in range(FRAMES))
        require(len(pcm) == PCM_BYTES, "bad_decoded_length")
        gaps = (b - a for a, b in zip(self.times, self.times[1:]))
        return dict(
            got=len(self.times),
            count=FRAMES,
            codec="opus",
            peak_gap_ms=round(max(gaps) * 1000, 2),
            seconds=round(self.times[-1] - self.times[0], 3),
            pcm=base64.b64encode(pcm).decode("ascii"),
        )


def exchange(link, voice, pcm):
    # Pace one outbound frame every 20 ms. Read independently up to the next
    # deadline so loss or reordering cannot stall the outgoing stream.
    received = Reception(voice)
    seq = 0
    sent_end = peer_end = False
    with voice._encoder() as encode:
        start = monotonic() + 0.040
        while not (peer_end and sent_end):
            now = monotonic()
            require(now < start + 15, "media_timeout")
            due = start + PERIOD * seq
            if seq == FRAMES:
                due += 0.200  # let the final datagrams arrive before reliable ping
            if not sent_end and now >= due:
                if seq == FRAMES:
                    link.send(type="control", data="ping")
                    sent_end = True
                else:
                    frame = voice._Frame.from_buffer_copy(pcm, seq * FRAME_BYTES)
                    raw = voice._HEADER.pack(1, seq) + encode(frame)
                    link.send(type="audio", data=base64.b64encode(raw).decode("ascii"))
                    seq += 1
                continue
            if peer_end:
                sleep(max(0, due - now))
                continue
            line = link.line(start + 15 if sent_end else due, optional=True)
            if line is not None:
                event = record(line)
                if event == {"type": "control", "data": "ping"}:
                    peer_end = True
                else:
                    received.add(event, monotonic())
    link.send(type="control", data="pong")
    link.expect("control", data="pong")
    return received


def talk(link, controller, voice, pcm, dial):
    if dial:
        link.send(type="connect")
    link.expect("connected", incoming=not dial)
    if dial:
        link.send(type="control", data="call")
        link.expect("control", data="answer")
    else:
        link.expect("control", data="call")
        link.send(type="control", data="answer")
    controller.send(phase="active", dial=dial)
    received = exchange(link, voice, pcm)
    if dial:
        link.send(type="control", data="hangup")
        link.send(type="disconnect")
    else:
        link.expect("control", data="hangup")
    link.expect("disconnected")
    controller.send(phase="closed", dial=dial, **received.result())


@contextmanager
def transport(helper, key, peer, bind, target):
    args = [
        helper,
        "run",
        "--key",
        key,
        "--peer-id",
        peer,
        "--bind",
        bind,
        "--peer-addr",
        target,
    ]
    with subprocess.Popen(
        args,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        bufsize=0,
    ) as proc:
        try:
            link = Channel(proc.stdout, proc.stdin)
            link.expect("ready")
            key.unlink()  # The long-lived helper already holds its identity in memory.
            yield link
            link.send(type="quit")
            require(proc.wait(timeout=5) == 0, "helper_failed")
        finally:
            proc.stdin.close()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=2)


def run(args):
    require(
        sys.platform in ("darwin", "linux")
        and sys.byteorder == "little"
        and os.getuid() == os.geteuid() != 0,
        "unsupported_user_or_system",
    )
    trusted(args.helper, executable=True)
    voice = codec(args.voice)
    host = Channel(sys.stdin, sys.stdout)
    first_dials = args.first == "dial"
    with tempfile.TemporaryDirectory(prefix="akita-peer-") as d:
        key = Path(d) / "identity"
        result = subprocess.run(
            [args.helper, "keygen", "--key", key],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=6,
            check=True,
        )
        info = key.lstat()
        require(
            stat.S_ISREG(info.st_mode)
            and stat.S_IMODE(info.st_mode) == 0o600
            and info.st_uid == os.geteuid()
            and info.st_nlink == 1
            and info.st_size == 32,
            "unsafe_key",
        )
        own = result.stdout.decode("ascii").removesuffix("\n")
        require(PUBLIC.fullmatch(own) and len(result.stdout) == 65, "bad_identity")
        host.send(phase="public", identity=own)
        peer, bind, target, pcm = configuration(
            host.line(monotonic() + 20, CONFIG_LIMIT), own, first_dials, args.loopback
        )
        with transport(args.helper, key, peer, bind, target) as link:
            host.send(phase="ready")
            for dial in (first_dials, not first_dials):
                require(host.line(monotonic() + 20, 2) == b"go", "expected_go")
                signal.alarm(25)
                try:
                    talk(link, host, voice, pcm, dial)
                finally:
                    signal.alarm(0)


def interrupt(*_):
    raise ProbeError("interrupted")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--helper", required=True, type=Path)
    parser.add_argument("--voice", required=True, type=Path)
    parser.add_argument("--first", required=True, choices=("dial", "answer"))
    parser.add_argument("--loopback", action="store_true")
    args = parser.parse_args()
    os.umask(0o077)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    for signum in (signal.SIGALRM, signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
        signal.signal(signum, interrupt)
    run(args)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        token = str(exc) if isinstance(exc, ProbeError) else "probe_failed"
        print(f"akita-peer: {token}", file=sys.stderr)
        sys.exit(1)
