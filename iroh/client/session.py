# SPDX-License-Identifier: GPL-2.0-only
"""One consenting call at a time over the paired Akita Iroh transport."""

import base64
from collections import deque
import json
import os
import re
import subprocess
import threading
import time


def transport_command(binary, key, peer_id, bind, peer_addr, lab_peer):
    """Only the two provisioned guest addresses are valid for this profile."""
    if (lab_peer not in (1, 2) or bind != f"10.77.0.{lab_peer}:7777"
            or peer_addr != f"10.77.0.{3 - lab_peer}:7777"):
        raise ValueError("Expected the isolated lab pair on UDP port 7777")
    if not re.fullmatch("[0-9a-fA-F]{64}", peer_id):
        raise ValueError("Expected a 32-byte peer ID in hex")
    return [binary, "run", "--key", key, "--peer-id", peer_id.lower(),
            "--bind", bind, "--peer-addr", peer_addr]


class Transport:
    """Nonblocking NDJSON pipes to the local child, driven by a GLib fd watch."""

    def __init__(self, command):
        self.partial = b""
        self.process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=subprocess.DEVNULL, bufsize=0)
        self.fd = self.process.stdout.fileno()
        os.set_blocking(self.fd, False)
        os.set_blocking(self.process.stdin.fileno(), False)

    def read(self):
        try:
            chunk = os.read(self.fd, 8192)
        except BlockingIOError:
            return []
        if not chunk:
            raise EOFError
        lines = (self.partial + chunk).split(b"\n")
        if any(len(line) > 1024 for line in lines):
            raise ValueError("Oversize transport line")
        self.partial = lines.pop()
        events = [json.loads(line) for line in lines]
        if not all(isinstance(event, dict) for event in events):
            raise ValueError("Invalid transport event")
        return events

    def send(self, kind, data=None):
        event = {"type": kind}
        if data is not None:
            event["data"] = data
        # Each command fits in one atomic Linux pipe write. Never stall the
        # controls behind a blocked child or enqueue old audio for later.
        line = json.dumps(event, separators=(",", ":")).encode("ascii") + b"\n"
        try:
            if os.write(self.process.stdin.fileno(), line) != len(line):
                raise OSError("Short transport write")
        except BlockingIOError:
            if kind != "audio":
                raise

    def close(self):
        try:
            self.send("quit")
        except OSError:
            pass
        self.process.stdin.close()
        try:
            self.process.wait(timeout=0.5)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
        finally:
            self.process.stdout.close()


class Outgoing:
    """A bounded voice-worker mailbox. Schedule at most one main-loop drain."""

    def __init__(self, defer, drain):
        self.defer = defer
        self.drain = drain
        self.frames = deque(maxlen=4)
        self.lock = threading.Lock()

    def put(self, packet):
        with self.lock:
            wake = not self.frames
            self.frames.append(packet)
        if wake:
            self.defer(self.drain, self)

    def take(self):
        with self.lock:
            frames = list(self.frames)
            self.frames.clear()
            return frames


class Session:
    """All transitions, transport writes and Voice calls run on the UI thread."""

    RING_SECONDS = 30
    PING_INTERVAL = 2
    PONG_TIMEOUT = 8
    AUDIO_TIMEOUT = 10
    LIVE = ("ringing", "incoming", "active")

    def __init__(self, send, voice_factory, defer, changed, clock=time.monotonic):
        self.send = send
        self.voice_factory = voice_factory
        self.defer = defer
        self.changed = changed
        self.clock = clock
        self.voice = self.outgoing = None
        self.muted = False
        self.state = "starting"
        self.status = "Starting Iroh…"
        self.deadline = clock() + 12

    def _set(self, state, status, timeout=None):
        self.state = state
        self.status = status
        self.deadline = self.clock() + timeout if timeout else None
        self.changed()

    def _write(self, kind, data=None):
        try:
            self.send(kind, data)
            return True
        except OSError:
            self.lost()
            return False

    def lost(self):
        """A failed child can only be replaced by restarting the listener."""
        self._stop_audio()
        self._set("error", "Iroh unavailable")

    def call(self):
        if self.state == "idle":
            self._set("calling", "Connecting…", 12)
            self._write("connect")

    def answer(self):
        if self.state == "incoming" and self._write("control", "answer"):
            self._activate()

    def hangup(self):
        if self.state == "incoming":
            self._end("Call declined", "decline")
        elif self.state in ("ringing", "active"):
            self._end("Call ended", "hangup")
        elif self.state in ("calling", "waiting"):
            self._end("Call cancelled")

    def toggle_mute(self):
        if self.state != "active":
            return
        try:
            self.voice.mute(not self.muted)
        except (OSError, RuntimeError):
            self._end("Audio unavailable", "hangup")
            return
        self.outgoing.take()  # discard any queued frames from before this tap
        self.muted = not self.muted
        self.status = "You’re muted" if self.muted else "Connected"
        self.changed()

    def _activate(self):
        # Bind callbacks to a fresh mailbox. Late worker events from a previous
        # call must never send voice or end a new call.
        box = self.outgoing = Outgoing(self.defer, self._transmit)
        try:
            self.voice = self.voice_factory(
                box.put, lambda _reason: self.defer(self._audio_failed, box)
            )
            self.voice.start()
        except (OSError, RuntimeError, ValueError):
            self._end("Audio unavailable", "hangup")
            return
        self.started = self.last_audio = self.last_pong = self.clock()
        self._set("active", "Connected")

    def _audio_failed(self, box):
        if self.outgoing is box:
            self._end("Audio unavailable", "hangup")

    def _transmit(self, box):
        for packet in box.take():
            if self.outgoing is not box or self.state != "active":
                return
            if 0 < len(packet) <= 512:
                self._write("audio", base64.b64encode(packet).decode("ascii"))

    def _receive(self, data):
        if self.state != "active" or not isinstance(data, str) or len(data) > 684:
            return
        try:
            packet = base64.b64decode(data, validate=True)
        except ValueError:
            return
        if 0 < len(packet) <= 512:
            self.last_audio = self.clock()
            self.voice.receive(packet)

    def _stop_audio(self):
        self.outgoing = None
        self.muted = False
        if self.voice is not None:
            voice, self.voice = self.voice, None
            voice.stop()

    def _ending(self, result):
        self._stop_audio()
        # Do not enable redial until the old connection has been retired.
        self.result = result
        self._set("ending", "Ending call…", 5)

    def _end(self, result, token=None):
        self._ending(result)
        if token is None or self._write("control", token):
            self._write("disconnect")

    def _ring(self, incoming):
        self.last_pong = self.clock()
        self.next_ping = self.last_pong + self.PING_INTERVAL
        if incoming:
            self._set("incoming", "Incoming call", self.RING_SECONDS)
        else:
            self._set("ringing", "Ringing…", self.RING_SECONDS)
            self._write("control", "call")

    def _control(self, token):
        if token == "call" and self.state == "waiting":
            self._ring(True)
        elif token == "call" and self.state == "ringing":
            self._end("Peer busy", "busy")
        elif token == "answer" and self.state == "ringing":
            self._activate()
        elif token in ("decline", "busy") and self.state == "ringing":
            self._end("Call declined" if token == "decline" else "Peer busy")
        elif token == "hangup" and self.state in (*self.LIVE, "waiting"):
            self._end("Call ended")
        elif token == "ping" and self.state in self.LIVE:
            self._write("control", "pong")
        elif token == "pong" and self.state in self.LIVE:
            self.last_pong = self.clock()

    def event(self, message):
        kind, data = message.get("type"), message.get("data")
        if kind == "ready" and self.state == "starting":
            self._set("idle", "Ready to call")
        elif kind == "connected" and self.state in ("calling", "idle"):
            incoming = message.get("incoming")
            if self.state == "calling" and incoming is False:
                self._ring(False)
            elif self.state == "idle" and incoming is True:
                self._set("waiting", "Waiting for invite…", 5)
            else:
                self._end("Peer busy", "busy")
        elif kind == "control":
            self._control(data)
        elif kind == "audio":
            self._receive(data)
        elif kind == "disconnected" and self.state not in ("starting", "idle", "error"):
            self._stop_audio()
            self._set("idle", self.result if self.state == "ending" else "Connection lost")
        elif kind == "error":
            if self.state == "starting":
                self.lost()
            elif data in ("connect_failed", "session_failed") and self.state not in ("idle", "ending", "error"):
                # Rust already retired this connection and will emit disconnected.
                self._ending("Peer unavailable" if self.state == "calling" else "Connection lost")

    def tick(self):
        now = self.clock()
        if self.deadline is not None and now >= self.deadline:
            if self.state in ("starting", "ending"):
                self.lost()
            elif self.state in ("incoming", "ringing"):
                self._end("No answer", "hangup")
            else:
                self._end("Connection timed out")
        elif self.state in self.LIVE:
            if now - self.last_pong >= self.PONG_TIMEOUT:
                self._end("Connection lost", "hangup")
            elif self.state == "active" and now - self.last_audio >= self.AUDIO_TIMEOUT:
                self._end("Audio timed out", "hangup")
            elif now >= self.next_ping:
                self.next_ping = now + self.PING_INTERVAL
                self._write("control", "ping")
