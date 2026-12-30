# SPDX-License-Identifier: GPL-2.0-only
"""Manjaro Mobile Chat v1. This module does not depend on a GTK display."""

from collections import deque
from dataclasses import dataclass
import ipaddress
import json
import os
from pathlib import Path
import queue
import re
import stat
import subprocess
import threading
import time


HELPER = "/usr/local/bin/mm-chat"
QR = "/usr/bin/qrencode"
WAITING = "Waiting for delivery confirmations. Try again shortly."
NETWORKS = tuple(map(ipaddress.IPv4Network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))
ERRORS = {
    "invalid_invite": "Check the invite and try again.",
    "self_peer": "Use the other person's invite.",
    "invalid_text": "Use plain text up to 4,096 bytes.",
    "invalid_tag": "Please start a new sharing session.",
    "not_connected": "This chat is no longer connected.",
    "wrong_peer": "That request is no longer available.",
    "busy": "Another connection is in progress.",
    "invalid_start": "Check your local address and try again.",
    "identity_failed": "Could not open your private identity.",
    "bind_failed": "Address unavailable. Refresh the list.",
    "relay_unavailable": "Relay unavailable. Check your Internet connection and try again.",
    "relay_lost": "Relay connection lost. Start sharing again for a new invite.",
}
REASONS = {
    "cancelled": "Request cancelled.",
    "declined": "Request declined.",
    "ended": "Chat ended.",
    "timeout": "The request expired.",
    "unreachable": "Peer unreachable. Check the network.",
    "lost": "Connection lost.",
    "busy": "The other person is busy.",
    "protocol": "The other app could not connect.",
}


def eligible(address):
    # Keep the range in sync with the core, including reserved link-local blocks.
    return (any(address in block for block in NETWORKS)
            or (address.is_link_local and 1 <= address.packed[2] <= 254))


def local_addresses(loopback=False):
    """The picker lists assigned IPv4 addresses. It never probes the LAN."""
    if loopback:
        return [("127.0.0.1", "Loopback test")]
    try:
        result = subprocess.run(
            # ip -4 drops the link-layer address needed to identify lab NICs.
            # Retain link metadata and select only inet records below.
            ["ip", "-j", "address", "show", "up"], stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=2, check=True
        )
        rows = json.loads(result.stdout)
        found = {}
        for link in rows:
            flags = set(link.get("flags", []))
            name = link["ifname"]
            if "UP" not in flags or flags & {"LOOPBACK", "NO-CARRIER"}:
                continue
            if not isinstance(name, str) or not name.isprintable():
                continue
            # The private virtual lab gives both guests the same control
            # address on eth0. Only eth1 can reach the other guest.
            if name == "eth0" and link.get("address") in {"52:54:00:ab:22:01", "52:54:00:ab:22:02"}:
                continue
            for info in link.get("addr_info", []):
                if info.get("family") != "inet" or info.get("tentative") or info.get("dadfailed"):
                    continue
                addr = ipaddress.IPv4Address(info["local"])
                if eligible(addr) and str(addr) != info.get("broadcast"):
                    found[str(addr)] = name
        # Prefer wireless LAN when it is available alongside USB control.
        return sorted(found.items(), key=lambda item: not item[1].startswith("wl"))
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError, AttributeError):
        return []


def identity_dir(*, relay=False):
    base = Path(os.environ.get("XDG_STATE_HOME", ""))
    if not base.is_absolute():
        base = Path.home() / ".local" / "state"
    path = base / ("mm-chat-relay" if relay else "mm-chat")
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700:
        raise OSError("Unsafe identity directory")
    return str(path)


def _profile(relay, peer, address=None):
    if type(relay) is not bool or type(peer) is not bool or (relay and peer):
        raise ValueError("Choose one sharing mode")
    if (relay or peer) and address is not None:
        raise ValueError("Internet sharing cannot use a local address")
    return "peer" if peer else "relay" if relay else "lan"


def invite_text(value, *, relay=None, peer=None):
    if not isinstance(value, str):
        raise ValueError(ERRORS["invalid_invite"])
    value = value.strip()
    if not re.fullmatch(r"[!-~]{1,256}", value):
        raise ValueError(ERRORS["invalid_invite"])
    # QR rendering also accepts an already-validated invite without a mode.
    if relay is None and peer is None:
        return value
    profile = _profile(False if relay is None else relay, False if peer is None else peer)
    if profile == "lan":
        if value.startswith(("mmr1.", "mmp1.")):
            raise ValueError(ERRORS["invalid_invite"])
    else:
        prefix = "mmp1" if peer else "mmr1"
        if not re.fullmatch(prefix + r"\.[A-Za-z0-9_-]+={0,2}", value):
            raise ValueError(ERRORS["invalid_invite"])
    return value


def relay_name(value):
    if not isinstance(value, str) or len(value) > 254:
        raise ValueError("Invalid relay name")
    host = value.removesuffix(".")
    if len(host) > 253 or not all(re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?", part)
                                  for part in host.split(".")):
        raise ValueError("Invalid relay name")
    return host


def qr_png(invite):
    """Use optional local qrencode with stdin and an in-memory PNG."""
    result = subprocess.run([QR, "-t", "PNG", "-m", "4", "-s", "3", "-l", "M", "-o", "-"],
                            input=invite_text(invite).encode("ascii"), stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, check=True, timeout=2)
    return result.stdout


def valid_text(text):
    if not isinstance(text, str) or len(text) > 4096 or not text.strip():
        return False
    if re.search(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\ud800-\udfff]", text):
        return False
    return len(text.encode("utf-8")) <= 4096


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-f0-9]{64}", value):
        raise ValueError("Invalid endpoint ID")
    return value


def grouped_id(value):
    value = identifier(value)
    return "\n".join(" ".join(value[i:i + 4] for i in range(start, start + 16, 4))
                     for start in range(0, 64, 16))


class Endpoint:
    """Two bounded queues keep pipe I/O and child shutdown off the GTK loop."""

    def __init__(self, helper, address=None, *, relay=False, peer=False, voice=False, relay_voice=False):
        profile = _profile(relay, peer, address)
        if type(voice) is not bool or type(relay_voice) is not bool:
            raise ValueError("Expected explicit call settings")
        if profile != "lan":
            if voice:
                raise ValueError("Internet sharing cannot use local call settings")
            start = {"type": "start", "dir": identity_dir(relay=True), "profile": profile}
            if relay_voice:
                start["relay_voice"] = True
        else:
            if relay_voice:
                raise ValueError("Internet calls require Internet sharing")
            if not address:
                raise ValueError("Choose a local address")
            start = {"type": "start", "dir": identity_dir(), "bind": address, "port": 0}
            if voice:
                start["voice"] = True
        self.voice_enabled = voice or relay_voice
        if self.voice_enabled:
            from voice_lab import Mailbox
            self.inbox, self.outbox = Mailbox(128), Mailbox(32)
        else:
            self.inbox = queue.Queue(maxsize=128)
            self.outbox = queue.Queue(maxsize=32)
        self.closed = threading.Event()
        self.failed = threading.Event()
        self.process = subprocess.Popen(
            [helper, "--stdio"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
        )
        self.send(start)
        for target in (self._reader, self._writer):
            threading.Thread(target=target, daemon=True).start()

    def send(self, command):
        if self.closed.is_set() or self.failed.is_set():
            raise OSError("Endpoint stopped")
        try:
            self.outbox.put_nowait(command)
        except queue.Full:
            raise OSError("Endpoint busy") from None

    def _reader(self):
        try:
            with self.process.stdout as stream:
                while not self.closed.is_set():
                    line = stream.readline(32769)
                    if not line.endswith(b"\n"):
                        break
                    event = json.loads(line.decode("utf-8"))
                    if not isinstance(event, dict):
                        break
                    self.inbox.put(event, timeout=1)
                    del line, event
        except (OSError, ValueError, RecursionError, queue.Full):
            pass
        finally:
            self.failed.set()

    def _writer(self):
        try:
            with self.process.stdin as stream:
                if self.voice_enabled:
                    self.outbox.write_pipe(stream.fileno(), self.closed, self.failed)
                    return
                while True:
                    item = self.outbox.get()
                    if self.closed.is_set():
                        stream.write(b'{"type":"stop"}\n')
                        return
                    data = json.dumps(item, ensure_ascii=False, separators=(",", ":"))
                    stream.write(data.encode("utf-8") + b"\n")
                    stream.flush()
                    del item, data
        except (OSError, ValueError):
            self.failed.set()

    def events(self):
        for _ in range(64):
            if self.voice_enabled and self.failed.is_set():
                yield {"type": "stopped"}
                return
            try:
                yield self.inbox.get_nowait()
            except queue.Empty:
                if self.failed.is_set():
                    yield {"type": "stopped"}
                return

    def discard_audio(self):
        if self.voice_enabled:
            self.outbox.discard_audio()
            self.inbox.discard_audio()

    def stop(self):
        if self.closed.is_set():
            return
        self.closed.set()
        self.discard_audio()
        try:
            self.outbox.put_nowait(None)
        except queue.Full:
            pass  # The next pending write will send stop instead.
        threading.Thread(target=self._reap, daemon=False).start()

    def _reap(self):
        try:
            self.process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()


@dataclass(eq=False)
class Message:
    text: str
    tag: int
    outgoing: bool
    delivered: bool = False


class Chat:
    """A foreground listener owns one identity and at most one conversation."""

    def __init__(self, emit, address=None, *, relay=False, peer=False):
        self.emit = emit
        self.address = address
        self.profile = _profile(relay, peer, address)
        self.internet = self.profile != "lan"
        self.peer_mode = peer
        self.relay_mode = relay
        self.relay = self.route = ""
        self.state = "starting"
        self.notice = self.peer = self.own_id = self.invite = self.addr = ""
        self.next_tag = 1
        self.messages = deque(maxlen=100)
        self.pending = set()
        self.started = time.monotonic()

    def parse_invite(self, value):
        return invite_text(value, relay=self.relay_mode, peer=self.peer_mode)

    def connect(self, value):
        if self.state != "ready":
            return
        self.emit({"type": "connect", "invite": self.parse_invite(value)})
        self.notice = ""
        self.state = "dialing"

    def respond(self, peer, accept):
        # Bind the button to the exact ID that was displayed when it appeared.
        if self.state != "incoming" or self.peer != peer:
            return
        self.emit({"type": "accept" if accept else "decline", "peer": peer})
        self.state = "accepting" if accept else "closing"
        self.notice = ""

    def disconnect(self):
        if self.state in ("connected", "connecting", "dialing", "accepting"):
            self.emit({"type": "disconnect"})
            self.messages.clear()
            self.pending.clear()
            self.notice = self.route = ""
            self.state = "closing"

    def send(self, text):
        text = text.replace("\r\n", "\n")
        if self.state != "connected" or not valid_text(text):
            return False
        if self.next_tag > 2147483647:
            self.notice = ERRORS["invalid_tag"]
            return False
        if len(self.pending) >= 32:
            self.notice = WAITING
            return False
        self.emit({"type": "send", "tag": self.next_tag, "text": text})
        self.messages.append(Message(text, self.next_tag, True))
        self.pending.add(self.next_tag)
        self.next_tag += 1
        self.notice = ""
        return True

    def clear(self):
        self.messages.clear()
        self.pending.clear()
        self.own_id = self.invite = self.peer = self.addr = self.relay = self.route = ""
        self.state = "stopped"

    def event(self, event):
        kind = event.get("type")
        if kind == "stopped":
            if self.state == "stopped":
                return
            self.notice = ("Sharing did not start. Check the helper version."
                           if self.peer_mode and self.state == "starting" else "Sharing stopped. Try again.")
            self.clear()
        elif kind == "error":
            code = event.get("code")
            self.notice = ERRORS.get(code, "Chat request failed.")
            if self.relay_mode and code == "invalid_start":
                self.notice = "Could not start with these relay settings. Check the helper version and try again."
            if self.peer_mode and self.state == "starting" and code in ("invalid_start", "invalid_command"):
                self.notice = "Could not start with the direct option. Check the helper version and try again."
            if self.state in ("starting", "closing") or code in ("relay_unavailable", "relay_lost"):
                self.clear()
            elif self.state == "dialing":
                self.state = "ready"
            elif self.state == "accepting":
                self.state = "incoming"
        elif kind == "ready" and self.state == "starting":
            own_id = identifier(event.get("id"))
            invite = self.parse_invite(event.get("invite"))
            if self.internet:
                if event.get("profile") != self.profile or "addr" in event:
                    raise ValueError("Unexpected sharing mode")
                self.relay = relay_name(event.get("relay"))
            else:
                if event.get("profile", "lan") != "lan" or "relay" in event:
                    raise ValueError("Unexpected sharing mode")
                addr = event.get("addr")
                if not isinstance(addr, str):
                    raise ValueError("Invalid address")
                ip, _, port = addr.partition(":")
                if ip != self.address or not re.fullmatch("[1-9][0-9]{0,4}", port) or int(port) > 65535:
                    raise ValueError("Invalid address")
                self.addr = addr
            self.own_id, self.invite = own_id, invite
            self.state = "ready"
        elif kind == "connecting" and self.state == "dialing":
            self.peer = identifier(event.get("peer"))
            self.state = "connecting"
        elif kind == "incoming" and self.state in ("ready", "dialing"):
            self.peer = identifier(event.get("peer"))
            self.notice = ""
            self.state = "incoming"
        elif kind == "connected" and self.state != "closing":
            if self.state not in ("connecting", "accepting") or identifier(event.get("peer")) != self.peer:
                raise ValueError("Unexpected connection")
            self.notice = ""
            self.state = "connected"
            self.route = "checking" if self.peer_mode else ""
        elif kind == "path" and self.peer_mode and self.state == "connected":
            route = event.get("route")
            if event.get("peer") == self.peer and route in ("checking", "direct", "relay"):
                self.route = route
        elif kind == "message" and self.state == "connected":
            tag, text = event.get("tag"), event.get("text")
            if (event.get("peer") == self.peer and type(tag) is int and 0 < tag <= 2147483647 and valid_text(text)):
                self.messages.append(Message(text, tag, False))
        elif kind == "delivered" and self.state == "connected":
            tag = event.get("tag")
            if type(tag) is not int or tag not in self.pending:
                return
            self.pending.remove(tag)
            if self.notice == WAITING:
                self.notice = ""
            for message in self.messages:
                if message.outgoing and message.tag == tag:
                    message.delivered = True
        elif kind == "disconnected" and self.own_id:
            self.messages.clear()
            self.pending.clear()
            self.peer = self.route = ""
            self.state = "ready"
            self.notice = REASONS.get(event.get("reason"), "Chat ended.")
