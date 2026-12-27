# SPDX-License-Identifier: GPL-2.0-only
"""Black-box CLI test. Uses only ephemeral keys, local UDP sockets and pipes."""

import base64
import json
import re
import select
import socket
import stat
import subprocess
import sys
import tempfile
from contextlib import ExitStack, contextmanager
from pathlib import Path


def available_addresses(count):
    # Reserve all ephemeral ports simultaneously to keep them distinct.
    with ExitStack() as stack:
        result = []
        for _ in range(count):
            sock = stack.enter_context(socket.socket(socket.AF_INET, socket.SOCK_DGRAM))
            sock.bind(("127.0.0.1", 0))
            result.append("127.0.0.1:%d" % sock.getsockname()[1])
        return result


def invoke(*args, error=None):
    p = subprocess.run(args, capture_output=True, input=b"", timeout=15)
    if error is None:
        assert p.returncode == 0 and p.stderr == b"", "unexpected startup failure"
    else:
        assert p.returncode != 0 and p.stdout == b"", "unsafe startup"
        assert p.stderr == f"akita-iroh: {error}\n".encode(), "unexpected diagnostic"
    return p.stdout


def identity(binary, path):
    line = invoke(binary, "keygen", "--key", path)
    assert re.fullmatch(rb"[0-9a-f]{64}\n", line), "invalid public ID"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert path.stat().st_size == 32
    return line.decode().strip()


def run_args(binary, key, peer_id, local, remote):
    return [
        binary,
        "run",
        "--key",
        key,
        "--peer-id",
        peer_id,
        "--bind",
        local,
        "--peer-addr",
        remote,
    ]


class Peer:
    def __init__(self, proc):
        self.proc = proc

    def send(self, kind, **fields):
        self.raw(json.dumps({"type": kind, **fields}).encode())

    def raw(self, line):
        self.proc.stdin.write(line + b"\n")

    def expect(self, kind, **fields):
        if not select.select([self.proc.stdout], [], [], 15)[0]:
            raise AssertionError(f"timeout waiting for {kind}")
        line = self.proc.stdout.readline()
        if not line:
            raise AssertionError(f"endpoint exited waiting for {kind}")
        event = json.loads(line)
        if event != {"type": kind, **fields}:
            raise AssertionError(f"expected {kind}, received {event.get('type')}")

    def signal(self, other, token):
        self.send("control", data=token)
        other.expect("control", data=token)

    def dial(self, other):
        self.send("connect")
        self.expect("connected", incoming=False)
        other.expect("connected", incoming=True)
        self.signal(other, "call")

    def end(self, other, reason):
        self.send("control", data=reason)
        self.send("disconnect")
        other.expect("control", data=reason)
        other.expect("disconnected")
        self.expect("disconnected")


@contextmanager
def endpoint(*args):
    with subprocess.Popen(
        run_args(*args),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        bufsize=0,
    ) as proc:
        peer = Peer(proc)
        try:
            peer.expect("ready")
            yield peer
            # Deliberately keep the pipe open until the helper has exited.
            peer.send("quit")
            assert proc.wait(timeout=10) == 0
            assert proc.stdout.read() == b"" and proc.stderr.read() == b""
        finally:
            if proc.poll() is None:
                proc.kill()


def check_keys(binary, key, local_id, peer_id, local, remote):
    invoke(binary, "keygen", "--key", key, error="key_create_failed")
    args = run_args(binary, key, peer_id, local, remote)
    key.chmod(0o644)
    invoke(*args, error="unsafe_key")
    key.chmod(0o600)
    link = key.with_suffix(".symlink")
    link.symlink_to(key)
    invoke(*run_args(binary, link, peer_id, local, remote), error="key_open_failed")
    invoke(*run_args(binary, key, local_id, local, remote), error="self_peer")
    invoke(*run_args(binary, key, "abc", local, remote), error="bad_peer_id")
    invoke(
        *run_args(binary, key, peer_id, local, "localhost:9000"), error="bad_peer_addr"
    )
    short = key.with_suffix(".short")
    short.write_bytes(b"short")
    short.chmod(0o600)
    invoke(*run_args(binary, short, peer_id, local, remote), error="bad_key")


def check_inputs(peer):
    for bad in (b"{", b"\xff", b"x" * 16384, b'{"type":"connect","peer":"other"}'):
        peer.raw(bad)
        peer.expect("error", data="bad_command")
    for bad in ("", "?", base64.b64encode(b"a" * 513).decode()):
        peer.send("audio", data=bad)
        peer.expect("error", data="bad_audio")
    peer.send("control", data="arbitrary")
    peer.expect("error", data="bad_control")
    peer.send("control", data="call")
    peer.expect("error", data="not_connected")


def test_pair(binary, temp):
    key_a, key_b, key_c = [temp / name for name in ("a", "b", "c")]
    ida, idb, idc = [identity(binary, key) for key in (key_a, key_b, key_c)]
    addr_a, addr_b, addr_c = available_addresses(3)
    check_keys(binary, key_a, ida, idb, addr_a, addr_b)
    with endpoint(binary, key_b, ida, addr_b, addr_a) as b:
        # A third identity dials the correct destination. The destination must
        # reject it before either controller observes a connected event.
        with endpoint(binary, key_c, idb, addr_c, addr_b) as c:
            c.send("connect")
            c.expect("error", data="connect_failed")
            c.expect("disconnected")

        # A valid caller dials B's port while expecting C's public key.
        with endpoint(binary, key_a, idc, addr_a, addr_b) as wrong:
            wrong.send("connect")
            wrong.expect("error", data="connect_failed")
            wrong.expect("disconnected")

        # Cancel an outbound dial to the currently unbound A port.
        b.send("connect")
        b.send("disconnect")
        b.expect("disconnected")
        with endpoint(binary, key_a, idb, addr_a, addr_b) as a:
            check_inputs(a)
            a.dial(b)
            b.signal(a, "answer")
            for sender, receiver in [(a, b), (b, a)]:
                for payload in (b"\0", bytes(range(256)) * 2):
                    encoded = base64.b64encode(payload).decode()
                    sender.send("audio", data=encoded)
                    receiver.expect("audio", data=encoded)
            a.signal(b, "ping")
            b.signal(a, "pong")
            a.end(b, "hangup")
            b.dial(a)
            a.end(b, "decline")
            a.dial(b)
            b.end(a, "busy")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without Python optimization")
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python3 tests/loopback.py /path/to/akita-iroh")
    with tempfile.TemporaryDirectory() as tmp:
        test_pair(sys.argv[1], Path(tmp))
    print(
        "PASS key handling, peer rejection, cancellation, signaling, datagrams and redial"
    )
