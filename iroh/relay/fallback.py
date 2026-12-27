# SPDX-License-Identifier: GPL-2.0-only
"""Exercise a real HTTPS Iroh relay in the loopback-only namespace from run.sh."""

import base64
import http.client
import os
import socket
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager, ExitStack
from pathlib import Path

from loopback import Peer, available_addresses, identity, run_args

RELAY = "https://127.0.0.1:33443/"


def check_isolation():
    if [name for _, name in socket.if_nameindex()] != ["lo"]:
        raise SystemExit("Need the private network namespace created by run.sh")
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.bind(("127.0.0.1", 0))
        try:
            sock.sendto(b"blocked", sock.getsockname())
        except PermissionError:
            return
        raise SystemExit("Direct UDP was not prohibited")


def certificates():
    def openssl(*args):
        subprocess.run(["openssl", *args], check=True, capture_output=True, timeout=10)

    request = (
        "req",
        "-new",
        "-newkey",
        "ec",
        "-pkeyopt",
        "ec_paramgen_curve:prime256v1",
        "-nodes",
        "-batch",
    )
    # Two unrelated test CAs make certificate validation observable even in
    # the client build that can trust a private root.
    for name in ("other", "issuer"):
        openssl(
            *request,
            "-x509",
            "-days",
            "1",
            "-subj",
            f"/CN=Ephemeral relay test CA {name}",
            "-addext",
            "basicConstraints=critical,CA:TRUE,pathlen:0",
            "-addext",
            "keyUsage=critical,keyCertSign",
            "-keyout",
            "root.key",
            "-out",
            "root.pem",
        )
        openssl("x509", "-in", "root.pem", "-outform", "DER", "-out", f"{name}.der")
    openssl(
        *request,
        "-subj",
        "/CN=Local relay",
        "-keyout",
        "relay.key",
        "-out",
        "relay.csr",
    )
    Path("leaf.ext").write_text(
        "basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature\n"
        "extendedKeyUsage=serverAuth\nsubjectAltName=IP:127.0.0.1\n"
    )
    openssl(
        "x509",
        "-req",
        "-in",
        "relay.csr",
        "-CA",
        "root.pem",
        "-CAkey",
        "root.key",
        "-set_serial",
        "2",
        "-days",
        "1",
        "-extfile",
        "leaf.ext",
        "-out",
        "relay.pem",
    )
    Path("root.key").unlink()
    openssl(
        "verify",
        "-CAfile",
        "root.pem",
        "-purpose",
        "sslserver",
        "-verify_ip",
        "127.0.0.1",
        "relay.pem",
    )


def counters():
    client = http.client.HTTPConnection("127.0.0.1", 33909, timeout=2)
    try:
        client.request("GET", "/metrics")
        response = client.getresponse()
        assert response.status == 200
        lines = response.read().decode().splitlines()
    finally:
        client.close()
    result = {}
    for line in lines:
        if not line or line.startswith("#"):
            continue
        name, value = line.split()[:2]
        for counter in ("accepts", "bytes_sent", "bytes_recv", "http_connections"):
            if name.removesuffix("_total").endswith("_" + counter):
                result[counter] = int(value)
    assert len(result) == 4, "missing Iroh relay metrics"
    return result


@contextmanager
def server(binary, ids):
    Path("relay.toml").write_text(f"""
enable_quic_addr_discovery = false
http_bind_addr = "127.0.0.1:33080"
metrics_bind_addr = "127.0.0.1:33909"
enable_metrics = true
min_protocol_version = "iroh-relay-v3"
relay_urls = ["{RELAY}"]
access.allowlist = ["{ids[0]}", "{ids[1]}"]

[tls]
https_bind_addr = "127.0.0.1:33443"
cert_mode = "Manual"
manual_cert_path = "relay.pem"
manual_key_path = "relay.key"
""")
    with subprocess.Popen(
        [binary, "--config-path", "relay.toml"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    ) as proc:
        try:
            for _ in range(100):
                assert proc.poll() is None, "relay exited at startup"
                try:
                    counters()
                    break
                except ConnectionRefusedError:
                    time.sleep(0.05)
            else:
                raise AssertionError("timeout starting local relay")
            yield
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()


@contextmanager
def pair(binary, keys, ids, addresses, mode):
    with ExitStack() as stack:
        peers = []
        for i in (0, 1):
            args = run_args(binary, keys[i], ids[1 - i], addresses[i], addresses[1 - i])
            if mode == "relay-only":
                args = args[: args.index("--peer-addr")]
            if mode != "direct":
                args.extend(["--relay-url", RELAY])
            proc = stack.enter_context(
                subprocess.Popen(
                    args,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    bufsize=0,
                )
            )
            stack.callback(proc.kill)
            peer = Peer(proc)
            peer.expect("ready")
            peers.append(peer)
        yield peers
        for peer in peers:
            peer.send("quit")
            assert peer.proc.wait(timeout=10) == 0
            assert peer.proc.stdout.read() == b"" and peer.proc.stderr.read() == b""


@contextmanager
def registered_pair(*args):
    initial = counters()["accepts"]
    with pair(*args) as peers:
        for _ in range(150):
            if counters()["accepts"] >= initial + 2:
                break
            time.sleep(0.05)
        else:
            raise AssertionError("clients did not register with local relay")
        yield peers


def no_connection(caller):
    caller.send("connect")
    caller.expect("error", data="connect_failed")
    caller.expect("disconnected")


def exercise(a, b):
    a.dial(b)
    b.signal(a, "answer")
    a.signal(b, "ping")
    b.signal(a, "pong")
    # Isolate media traffic in the relay counters. Use synthetic bytes only.
    for sender, receiver in [(a, b), (b, a)]:
        before = counters()
        for seq in range(16):
            data = base64.b64encode(bytes([seq]) * 512).decode()
            sender.send("audio", data=data)
            receiver.expect("audio", data=data)
        after = counters()
        for key in ("bytes_sent", "bytes_recv"):
            assert after[key] - before[key] >= 16 * 512, "missing relay traffic"
    a.end(b, "hangup")
    b.dial(a)
    a.end(b, "decline")


def test(production, fixture, relay):
    check_isolation()
    certificates()
    keys = [Path("a.key"), Path("b.key")]
    ids = [identity(production, key) for key in keys]
    addresses = available_addresses(2)
    with server(relay, ids):
        with pair(production, keys, ids, addresses, "direct") as (a, _):
            no_connection(a)
        assert all(value == 0 for value in counters().values())
        print("PASS direct UDP blocked, zero default relay traffic")
        with pair(production, keys, ids, addresses, "fallback") as (a, _):
            no_connection(a)
        stats = counters()
        assert stats["http_connections"] > 0 and stats["accepts"] == 0
        print("PASS production helper rejected the private CA")
        Path("other.der").replace("test-root.der")
        with pair(fixture, keys, ids, addresses, "fallback") as (a, _):
            no_connection(a)
        rejected = counters()
        assert rejected["http_connections"] > stats["http_connections"]
        assert rejected["accepts"] == 0
        print("PASS test helper rejected an unrelated CA")
        Path("issuer.der").replace("test-root.der")

        wrong_ids = [identity(production, Path("c.key")), ids[1]]
        with registered_pair(fixture, keys, wrong_ids, addresses, "fallback") as (a, _):
            no_connection(a)
        assert counters()["bytes_sent"] > 0
        print("PASS pinned peer check rejected a mismatched caller through the relay")

        for mode in ("fallback", "relay-only"):
            before = counters()["bytes_sent"]
            with registered_pair(fixture, keys, ids, addresses, mode) as (a, b):
                exercise(a, b)
            check_isolation()
            sent = counters()["bytes_sent"] - before
            print(
                f"PASS {mode} via TLS relay v3, bidirectional signaling and 32 synthetic datagrams,"
                f" {sent} bytes forwarded including handshakes"
            )


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) != 4:
        raise SystemExit("Use run.sh with Python assertions enabled")
    binaries = [Path(name).resolve(strict=True) for name in sys.argv[1:]]
    with tempfile.TemporaryDirectory(dir=Path.cwd()) as tmp:
        os.chdir(tmp)
        try:
            test(*binaries)
        finally:
            os.chdir("..")
