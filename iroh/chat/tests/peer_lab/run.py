#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Offline mm-chat-peer-lab test with a private Linux loopback namespace."""

import argparse
import base64
from contextlib import ExitStack, chdir, closing
import http.client
from http.server import BaseHTTPRequestHandler, HTTPServer
import os
from pathlib import Path
import re
import resource
import runpy
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import threading
from time import monotonic, sleep
from types import SimpleNamespace


HERE = Path(__file__).resolve().parent
IROH = HERE.parents[2]
peer = SimpleNamespace(**runpy.run_path(str(HERE.parent / "peer.py")))
voice = peer.voice
sys.path.insert(0, str(IROH / "transport/tests"))
try:
    fixture = SimpleNamespace(**runpy.run_path(str(IROH / "relay/fallback.py")))
finally:
    sys.path.pop(0)

ENV = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C.UTF-8"}
IP = "127.0.0.1"
RELAY = "https://127.0.0.1:33443/"
CONFIG = f"""
enable_quic_addr_discovery = false
http_bind_addr = "{IP}:33080"
metrics_bind_addr = "{IP}:33909"
enable_metrics = true
min_protocol_version = "iroh-relay-v3"
relay_urls = ["{RELAY}"]
access.http.url = "http://{IP}:33910/admit"

[tls]
https_bind_addr = "{IP}:33443"
cert_mode = "Manual"
manual_cert_path = "relay.pem"
manual_key_path = "relay.key"
"""


def require(ok):
    if not ok:
        raise ValueError("fixture check failed")


def isolated():
    """Re-exec as namespace root. No network operations in the parent."""
    require(sys.platform == "linux" and os.getuid() == os.geteuid())
    net = os.readlink("/proc/self/ns/net")
    if os.getuid() != 0:
        require("MM_LAB_PARENT" not in os.environ)
        command = [
            "unshare",
            "--user",
            "--map-root-user",
            "--net",
            "--",
            sys.executable,
            "-IB",
            str(HERE / "run.py"),
            *sys.argv[1:],
        ]
        os.execvpe("unshare", command, {**ENV, "MM_LAB_PARENT": net})
        raise RuntimeError("namespace failed")
    parent = os.environ.get("MM_LAB_PARENT", "")
    require(re.fullmatch(r"net:\[\d+\]", parent) and net != parent)
    mapping = Path("/proc/self/uid_map").read_text().split()
    require(
        len(mapping) == 3
        and mapping[0] == "0"
        and int(mapping[1]) > 0
        and mapping[2] == "1"
    )
    # /sys can retain the outer mount's view of the network. Ask the kernel.
    require(socket.if_nameindex() == [(1, "lo")])


def ip(*args):
    subprocess.run(
        ["ip", *args],
        env=ENV,
        check=True,
        timeout=4,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def udp(blocked):
    for family, addr in ((socket.AF_INET, IP), (socket.AF_INET6, "::1")):
        with socket.socket(family, socket.SOCK_DGRAM) as sock:
            sock.settimeout(1)
            sock.bind((addr, 0))
            try:
                sock.sendto(b"x", sock.getsockname())
            except PermissionError:
                require(blocked)
            else:
                require(not blocked and sock.recv(2) == b"x")


def prohibit_udp():
    isolated()
    for version in ("-4", "-6"):
        ip(version, "rule", "add", "priority", "1000", "lookup", "local")
        ip(version, "rule", "del", "priority", "0")
        ip(version, "rule", "add", "priority", "1", "ipproto", "udp", "prohibit")
    udp(True)


class Admissions:
    """Observe keys at the relay's own authenticated admission boundary."""

    def __init__(self):
        self.lock = threading.Lock()
        self.failed = False
        self.bootstrap = set()
        self.fresh = set()
        self.retired = set()
        self.mode = "closed"

    def admit(self, endpoint):
        with self.lock:
            if re.fullmatch("[0-9a-f]{64}", endpoint):
                if endpoint in self.bootstrap:
                    return True
                if self.mode == "bootstrap" and len(self.bootstrap) < 2:
                    self.bootstrap.add(endpoint)
                    return True
                if self.mode in ("upgrade", "deny") and endpoint not in self.retired:
                    if endpoint in self.fresh or len(self.fresh) < 2:
                        self.fresh.add(endpoint)
                        return self.mode == "upgrade"
            self.failed = True
            return False

    def begin(self, mode):
        with self.lock:
            require(not self.failed and self.mode == "closed" and not self.fresh)
            self.mode = mode

    def confirm(self, a, b, *, finish=False):
        with self.lock:
            require(not self.failed and self.bootstrap == {a.id, b.id} and a.id != b.id)
            require(len(self.fresh) == (2 if self.mode in ("upgrade", "deny") else 0))
            if finish:
                self.retired.update(self.fresh)
                self.fresh.clear()
                self.mode = "closed"


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        ids = self.headers.get_all("X-Iroh-Endpoint-Id", [])
        value = ids[0] if self.path == "/admit" and len(ids) == 1 else ""
        data = b"true" if self.server.gate.admit(value) else b"false"
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class LocalHTTP(HTTPServer):
    # No reverse DNS, request logging or traceback containing request data.
    def server_bind(self):
        socket.socket.bind(self.socket, self.server_address)

    def handle_error(self, *args):
        with self.gate.lock:
            self.gate.failed = True

    def get_request(self):
        conn, client = super().get_request()
        conn.settimeout(2)
        return conn, client


def metrics():
    with closing(http.client.HTTPConnection(IP, 33909, timeout=2)) as client:
        client.request("GET", "/metrics")
        response = client.getresponse()
        require(response.status == 200)
        body = response.read(1 << 20)
    wanted = ("accepts", "disconnects", "bytes_sent", "bytes_recv")
    values = {}
    for line in body.decode().splitlines():
        if not line or line.startswith("#"):
            continue
        name, value = line.split()[:2]
        for item in wanted:
            if name.removesuffix("_total").endswith("_" + item):
                values[item] = int(value)
    require(len(values) == len(wanted))
    return values


def clients(number):
    deadline = monotonic() + 5
    while monotonic() < deadline:
        counts = metrics()
        if counts["accepts"] - counts["disconnects"] == number:
            return counts
        sleep(0.05)
    raise TimeoutError("relay client count")


def serve(stack, binary):
    access = stack.enter_context(LocalHTTP((IP, 33910), Handler))
    access.gate = Admissions()
    thread = threading.Thread(target=access.serve_forever, args=(0.05,), daemon=True)
    thread.start()
    stack.callback(thread.join, 3)
    stack.callback(access.shutdown)
    Path("relay.toml").write_text(CONFIG)
    proc = stack.enter_context(
        subprocess.Popen(
            [binary, "--config-path", "relay.toml"],
            # The relay initializes a TLS verifier even for local HTTP
            # admission. The diskless lab has no system trust store.
            env={**ENV, "SSL_CERT_FILE": str(Path("root.pem").resolve())},
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    )
    stack.callback(proc.kill)
    for _ in range(100):
        require(proc.poll() is None)
        try:
            require(metrics()["accepts"] == 0)
            return access.gate
        except ConnectionRefusedError:
            sleep(0.05)
    raise TimeoutError("relay startup")


class Local(peer.Peer):
    """Start only the staged helper, with a private per-process test root."""

    def __init__(self, stack, binary, *, audio=False, negative=False):
        path = Path(stack.enter_context(tempfile.TemporaryDirectory(dir="."))).resolve()
        issuer = Path("other.der" if negative else "issuer.der")
        (path / "test-root.der").write_bytes(issuer.read_bytes())
        self.process = subprocess.Popen(
            [binary, "--stdio"],
            cwd=path,
            bufsize=0,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env={
                **ENV,
                "HOME": str(path),
                "TMPDIR": str(path),
                "RUST_LOG": "off",
                "MM_PEER_LAB": "loopback",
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
        event = self.receive("startup", timeout=16)
        if negative:
            voice.verify(event, "error", code="relay_unavailable")
            self.expect("stopped")
            require(self.process.wait(timeout=4) != 0)
            return
        voice.verify(event, "ready", profile="peer", relay=IP)
        self.id, self.invite = event["id"], event["invite"]
        require("addr" not in event and re.fullmatch("[0-9a-f]{64}", self.id))
        require(re.fullmatch(r"mmp1\.[A-Za-z0-9_-]{66,251}", self.invite))
        raw = base64.urlsafe_b64decode(self.invite[5:] + "===")
        require(raw[:32].hex() == self.id and raw[48:] == RELAY.encode())
        require((path / "relay-identity").lstat().st_mode == stat.S_IFREG | 0o600)


def session(gate, a, b, *, route, deny=False, audio=False):
    peer.request(a, b)
    gate.confirm(a, b)
    gate.begin("deny" if deny else "upgrade")
    peer.accept(a, b, audio, (route,))
    gate.confirm(a, b)
    before = clients(2 if deny else 4)
    peer.exchange(a, b, 1, "សួស្តី 🌿")
    peer.exchange(b, a, 1, "ទទួលបានហើយ 🌏")
    peer.exchange(a, b, 2, "🌿" * 1024)
    peer.exchange(b, a, 2, "🌏" * 1024)
    if route == "relay":
        after = metrics()
        for counter in ("bytes_recv", "bytes_sent"):
            require(after[counter] - before[counter] >= 8192)
    if audio:
        peer.relay.call(a, b, 3)
    peer.quiet(a, b)
    a.allowed = b.allowed = ()
    voice.disconnect(b, a)
    clients(2)
    gate.confirm(a, b, finish=True)


def exercise(stack, binary, relay_binary, audio):
    fixture.certificates()
    gate = serve(stack, relay_binary)
    Local(stack, binary, negative=True)
    require(metrics()["accepts"] == 0)
    gate.begin("bootstrap")
    a, b = (Local(stack, binary, audio=audio) for _ in range(2))
    a.other, b.other = b, a
    gate.confirm(a, b, finish=True)
    clients(2)
    a.send("connect", invite="mmr1." + b.invite[5:])
    a.expect("error", code="invalid_invite")
    peer.request(a, b)
    b.send("accept", peer=b.id)
    b.expect("error", code="wrong_peer")
    b.send("decline", peer=a.id)
    for helper in (b, a):
        helper.expect("disconnected", reason="declined")
    peer.quiet(a, b)
    gate.confirm(a, b)
    print("TLS rejection and consent without additional identities passed.", flush=True)
    session(gate, a, b, route="direct", audio=audio)
    session(gate, b, a, route="direct", audio=audio)
    print("Direct sessions with distinct fresh identities passed.", flush=True)
    session(gate, a, b, route="relay", deny=True, audio=audio)
    print("Denied registrations retained the original relay stream.", flush=True)
    prohibit_udp()
    session(gate, b, a, route="relay", audio=audio)
    print("Upgraded session over the relay with UDP prohibited passed.", flush=True)
    a.stop()
    b.stop()
    clients(0)
    gate.confirm(a, b)
    require(len(gate.retired) == 8)


class Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(
            2,
            "Usage: run.py /absolute/mm-chat-peer-lab /absolute/iroh-relay [--voice]\n",
        )


def main():
    parser = Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("helper", type=Path)
    parser.add_argument("relay", type=Path)
    parser.add_argument(
        "--voice", action="store_true", help="Also test synthetic voice"
    )
    args = parser.parse_args()
    try:
        for path in (args.helper, args.relay):
            require(path.is_absolute() and path.resolve(strict=True) == path)
            require(path.is_file() and os.access(path, os.X_OK))
        require(args.helper.name == "mm-chat-peer-lab")
        isolated()
        os.umask(0o077)
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        signal.signal(signal.SIGALRM, voice.deadline)
        signal.signal(signal.SIGTERM, voice.deadline)
        signal.alarm(240)
        ip("link", "set", "dev", "lo", "up")
        udp(False)
        with (
            tempfile.TemporaryDirectory(prefix="peer-lab-") as tmp,
            chdir(tmp),
            ExitStack() as stack,
        ):
            exercise(stack, args.helper, args.relay, args.voice)
    except (Exception, KeyboardInterrupt):
        print("FAIL offline peer lab.", file=sys.stderr)
        return 1
    finally:
        signal.alarm(0)
    print("PASS offline peer lab.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
