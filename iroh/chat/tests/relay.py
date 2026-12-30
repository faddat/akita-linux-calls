#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Explicit live check via n0 relays. Both synthetic peers run on this computer."""

import argparse
import base64
from contextlib import ExitStack
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import peers  # noqa: E402


class RelayPeer(peers.Peer):
    def __init__(self, stack, binary, path):
        path.mkdir(mode=0o700)
        self.process = subprocess.Popen([binary, "--stdio"], stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                        bufsize=0, cwd=path, env={"HOME": str(path), "TMPDIR": str(path),
                                                                "PATH": os.defpath, "RUST_LOG": "off"})
        stack.callback(self.close)
        self.send("start", dir=str(path), profile="relay")
        ready = self.expect("ready", profile="relay")
        self.id = ready["id"]
        self.invite = ready["invite"]
        peers.check(re.fullmatch(r"[0-9a-f]{64}", self.id), "bad identity")
        peers.check("addr" not in ready and re.fullmatch(r"mmr1\.[A-Za-z0-9_-]{66,251}", self.invite),
                    "unexpected address or invite")
        raw = base64.urlsafe_b64decode(self.invite[5:] + "===")
        host = ready["relay"]
        peers.check(re.fullmatch(r"[a-z0-9-]+\.relay\.n0\.iroh\.link", host)
                    and self.id == raw[:32].hex() and raw[48:] == f"https://{host}./".encode(),
                    "unexpected relay")
        peers.check((path / "relay-identity").is_file() and not (path / "identity").exists(),
                    "wrong identity path")


def test(binary):
    with tempfile.TemporaryDirectory(prefix="mm-online-") as tmp, ExitStack() as stack:
        root = Path(tmp).resolve()
        a = RelayPeer(stack, binary, root / "a")
        b = RelayPeer(stack, binary, root / "b")
        peers.check(a.id != b.id, "identical identities")
        print("Both endpoints registered with a configured relay.", flush=True)
        a.reject("self_peer", "connect", invite=a.invite)
        a.reject("invalid_invite", "connect", invite="mm1." + "A" * 72)
        peers.request(a, b)
        b.send("decline", peer=a.id)
        b.expect("disconnected", reason="declined")
        a.expect("disconnected", reason="declined")
        print("Decline reached the caller.", flush=True)
        for caller, listener in ((a, b), (b, a)):
            peers.request(caller, listener)
            peers.accept(caller, listener)
            peers.exchange(caller, listener, 1, "សួស្តី · Iroh test 👋")
            peers.exchange(listener, caller, 1, "Received 🌏")
            peers.exchange(caller, listener, 2, peers.MAX_TEXT)
            peers.end(listener, caller)
            peers.quiet(a, b)
        a.stop()
        b.stop()


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("binary", type=Path, help="Trusted native mm-chat binary")
    parser.add_argument("--use-public-relays", required=True, action="store_true",
                        help="Contact n0 relays, exposing IP, temporary endpoint IDs and traffic metadata")
    args = parser.parse_args()
    os.umask(0o077)
    signal.signal(signal.SIGALRM, peers.deadline)
    signal.alarm(120)
    try:
        test(args.binary.resolve(strict=True))
    except peers.Failure as exc:
        print(f"FAIL public relay test ({exc})", file=sys.stderr)
        return 1
    except (Exception, KeyboardInterrupt) as exc:
        print(f"FAIL public relay test ({type(exc).__name__})", file=sys.stderr)
        return 1
    finally:
        signal.alarm(0)
    print("PASS relay chat, consent, two-way delivery, reverse reconnect and shutdown")
    return 0


if __name__ == "__main__":
    sys.exit(main())
