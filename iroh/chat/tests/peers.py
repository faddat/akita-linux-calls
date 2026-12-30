#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Exercise the mm-chat stdio API on loopback. Run with a trusted local binary."""

from __future__ import annotations

import base64
import json
import os
from pathlib import Path
import re
import select
import signal
import subprocess
import sys
import tempfile
from contextlib import ExitStack


LOOPBACK = "127.0.0.1"
MAX_TAG = 2**31 - 1
MAX_TEXT = "🌏" * 1024  # Exactly 4096 UTF-8 bytes.


class Failure(Exception):
    """Only fixed test descriptions may appear in diagnostics."""


def check(condition, description):
    if not condition:
        raise Failure(description)


def deadline(*_):
    raise Failure("overall deadline exceeded")


class Peer:
    def __init__(self, stack, command, directory):
        self.directory = directory
        self.process = subprocess.Popen(
            [*command, "--stdio"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, bufsize=0, cwd=directory,
            env={"HOME": str(directory), "TMPDIR": str(directory),
                 "PATH": os.defpath, "RUST_LOG": "off", "RUST_BACKTRACE": "0"},
        )
        stack.callback(self.close)
        self.send("start", dir=str(directory), bind=LOOPBACK, port=0)
        ready = self.expect("ready")
        self.id = ready["id"]
        self.invite = ready["invite"]
        check(re.fullmatch("[0-9a-f]{64}", self.id), "invalid identity format")
        check(re.fullmatch(r"mm1\.[A-Za-z0-9_-]{72}", self.invite), "invalid invite format")
        # Check the complete advertised destination before using any invite.
        self.raw = base64.urlsafe_b64decode(self.invite[4:])
        self.port = int.from_bytes(self.raw[36:38], "big")
        check(self.raw[:32].hex() == self.id and self.raw[32:36] == bytes((127, 0, 0, 1))
              and self.port and ready["addr"] == f"{LOOPBACK}:{self.port}",
              "invite and local endpoint differ")

    def close(self):
        if self.process.poll() is None:
            self.process.kill()
        self.process.wait(timeout=2)
        self.process.stdin.close()
        self.process.stdout.close()

    def send(self, kind, **fields):
        data = json.dumps(dict(type=kind, **fields), ensure_ascii=False).encode() + b"\n"
        while data:
            n = self.process.stdin.write(data)
            check(n, "command pipe closed")
            data = data[n:]

    def expect(self, kind, **fields):
        stream = self.process.stdout
        check(select.select([stream], [], [], 15)[0], f"timeout awaiting {kind}")
        line = stream.readline(32769)
        check(line.endswith(b"\n"), f"missing or oversized {kind}")
        event = json.loads(line.decode("utf-8"))
        check(isinstance(event, dict) and event.get("type") == kind, f"expected {kind}")
        for name, value in fields.items():
            check(type(event.get(name)) is type(value) and event[name] == value,
                  f"unexpected {kind} {name}")
        return event

    def reject(self, code, kind, **fields):
        self.send(kind, **fields)
        self.expect("error", code=code)

    def stop(self):
        self.send("stop")
        self.expect("stopped")
        check(self.process.wait(timeout=4) == 0, "unclean shutdown")
        check(not self.process.stdout.read(1), "extra event after shutdown")


def quiet(*peers):
    # stdout is unbuffered. Any later extra event also fails the next expect().
    outputs = [p.process.stdout for p in peers]
    check(not select.select(outputs, [], [], 0.15)[0], "unsolicited event")


def reject_mismatch(caller, listener, raw):
    # Synthetic invites keep the verified listener's loopback socket.
    check(raw[32:38] == listener.raw[32:38], "test destination changed")
    invite = "mm1." + base64.urlsafe_b64encode(raw).decode("ascii")
    caller.send("connect", invite=invite)
    caller.expect("connecting", peer=raw[:32].hex())
    ended = caller.expect("disconnected")
    check(ended.get("reason") in ("protocol", "lost", "unreachable", "timeout"),
          "wrong rejection reason")
    # Failed handshakes may be dropped before a listener session exists.
    if select.select([listener.process.stdout], [], [], 0.15)[0]:
        listener.expect("disconnected")
    quiet(caller, listener)


def request(caller, listener):
    caller.send("connect", invite=listener.invite)
    caller.expect("connecting", peer=listener.id)
    listener.expect("incoming", peer=caller.id)
    quiet(caller, listener)


def accept(caller, listener):
    listener.send("accept", peer=caller.id)
    listener.expect("connected", peer=caller.id)
    caller.expect("connected", peer=listener.id)


def exchange(sender, recipient, tag, text):
    sender.send("send", tag=tag, text=text)
    # The peer core acknowledges receipt before the test reads its event.
    sender.expect("delivered", tag=tag)
    recipient.expect("message", peer=sender.id, text=text, tag=tag)


def end(first, second):
    first.send("disconnect")
    first.expect("disconnected", reason="ended")
    second.expect("disconnected", reason="ended")


def exercise(command):
    with tempfile.TemporaryDirectory(prefix="chat-test-") as tmp, ExitStack() as stack:
        paths = [Path(tmp).resolve() / str(i) for i in range(3)]
        for path in paths:
            path.mkdir(mode=0o700)
        a, b, c = [Peer(stack, command, path) for path in paths]
        check(len({a.id, b.id, c.id}) == 3 and len({a.port, b.port, c.port}) == 3,
              "endpoints are not distinct")

        for value in ("", "x" * 257, b.invite[:-1], b.invite[:-1] + "!"):
            a.reject("invalid_invite", "connect", invite=value)
        a.reject("self_peer", "connect", invite=a.invite)
        reject_mismatch(a, b, c.raw[:32] + b.raw[32:])
        quiet(c)

        request(a, b)
        b.reject("wrong_peer", "decline", peer=c.id)
        b.send("decline", peer=a.id)
        b.expect("disconnected", reason="declined")
        a.expect("disconnected", reason="declined")

        request(a, b)
        b.reject("wrong_peer", "accept", peer=c.id)
        for peer in (a, b):
            peer.reject("not_connected", "send", tag=1, text="pending")
        quiet(a, b)
        accept(a, b)
        a.reject("busy", "connect", invite=c.invite)
        a.reject("invalid_command", "disconnect", extra=True)
        for tag in (0, MAX_TAG + 1):
            a.reject("invalid_tag", "send", tag=tag, text="limit")
        for text in ("", " \n\t", "a\x00b", "a\rb", MAX_TEXT + "x"):
            a.reject("invalid_text", "send", tag=2, text=text)
        exchange(a, b, 2, "សួស្តី មិត្តភក្តិ! 👋🏽\n\tLine 2 — e\u0301")
        exchange(b, a, 2, 'ឆ្លើយតប 🥭\n"quotes" \\ tab\t✅')
        for tag in (2, 1):
            a.reject("invalid_tag", "send", tag=tag, text="out of order")
        exchange(a, b, 3, MAX_TEXT)
        quiet(a, b)
        end(b, a)
        a.reject("not_connected", "send", tag=4, text="offline")

        # The same listeners require consent again, even in reverse.
        request(b, a)
        accept(b, a)
        exchange(b, a, 3, "reconnected")
        end(a, b)
        c.stop()

        b.stop()
        restarted = Peer(stack, command, b.directory)
        check(restarted.id == b.id, "identity changed after restart")
        check(restarted.raw[38:] != b.raw[38:], "invite token reused after restart")
        reject_mismatch(a, restarted, restarted.raw[:38] + b.raw[38:])
        request(a, restarted)
        accept(a, restarted)
        exchange(a, restarted, MAX_TAG, "x")
        exchange(restarted, a, 1, "🎉")
        end(a, restarted)
        a.stop()
        restarted.stop()


def main(args):
    usage = "Usage: peers.py [--binary] /path/to/mm-chat"
    if args in (["--help"], ["-h"]):
        print(usage)
        return 0
    if len(args) == 2 and args[0] == "--binary":
        args = args[1:]
    if len(args) != 1 or args[0].startswith("-"):
        print(usage, file=sys.stderr)
        return 2
    os.umask(0o077)
    signal.signal(signal.SIGALRM, deadline)
    signal.alarm(75)
    try:
        exercise([str(Path(args[0]).resolve(strict=True))])
    except Failure as exc:
        print(f"FAIL loopback chat ({exc})", file=sys.stderr)
        return 1
    except (Exception, KeyboardInterrupt) as exc:
        # Never print a child line, exception payload, traceback or path.
        print(f"FAIL loopback chat ({type(exc).__name__})", file=sys.stderr)
        return 1
    finally:
        signal.alarm(0)
    print("PASS loopback chat, consent, delivery, limits, reconnect and restart")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
