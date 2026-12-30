# SPDX-License-Identifier: GPL-2.0-only
"""Optional foreground voice protocol. All call decisions run on the GTK thread."""

import base64
from collections import deque
import json
import os
import queue
import re
import select
import subprocess
import threading
import time


FRAME_BYTES = 640
FRAME_AGE_NS = 60_000_000
CAPTURE_LIMIT_NS = 80_000_000
CONTROL_LIMIT_NS = 2_000_000_000
ACK_TIMEOUT = 4


def fresh(expires_ns, now):
    return type(expires_ns) is int and now < expires_ns < 1 << 64


def supported(helper):
    """Do not start a voice session with a text-only mm-chat executable."""
    try:
        result = subprocess.run([helper, "--voice-version"], stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=3, check=True)
        return result.stdout == b"1\n"
    except (OSError, subprocess.SubprocessError):
        return False


class Mailbox:
    """Prioritize control and chat. Never let PCM fill the reliable queue."""

    def __init__(self, capacity):
        self.capacity = capacity
        self.control = deque()
        self.audio = deque(maxlen=3)
        self.generation = 0
        self.changed = threading.Condition()

    def put(self, item, timeout=0):
        with self.changed:
            entry = time.monotonic_ns(), self.generation, item
            if item and item.get("type") == "voice_frame":
                self.audio.append(entry)
            else:
                if not self.changed.wait_for(lambda: len(self.control) < self.capacity, timeout):
                    raise queue.Full
                self.control.append(entry)
            self.changed.notify_all()

    put_nowait = put

    def _take(self, block=True):
        with self.changed:
            while True:
                if self.control:
                    self.changed.notify_all()
                    return self.control.popleft()
                while self.audio:
                    entry = self.audio.popleft()
                    if time.monotonic_ns() - entry[0] < FRAME_AGE_NS:
                        return entry
                if not block:
                    raise queue.Empty
                self.changed.wait()

    def get(self, block=True):
        return self._take(block)[2]

    def get_nowait(self):
        return self.get(False)

    def discard_audio(self):
        with self.changed:
            self.generation += 1
            self.audio.clear()

    def write_pipe(self, fd, closed, failed):
        """Only the helper's stdin worker owns fd. Closing it signals stop."""
        os.set_blocking(fd, False)
        atomic_limit = os.fpathconf(fd, "PC_PIPE_BUF")
        poller = select.poll()
        poller.register(fd, select.POLLOUT)
        while not closed.is_set() and not failed.is_set():
            queued, generation, command = self._take()
            if command is None:
                return
            line = json.dumps(command, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n"
            if command["type"] == "voice_frame":
                if len(line) > atomic_limit:
                    raise OSError("Voice frame exceeds pipe atomicity limit")
                # Mute and end invalidate even a frame already taken out of
                # the queue. Only the final nonblocking syscall holds the lock.
                with self.changed:
                    now = time.monotonic_ns()
                    if (generation == self.generation and not self.control
                            and not closed.is_set() and not failed.is_set()
                            and now - queued < FRAME_AGE_NS and fresh(command.get("expires_ns"), now)):
                        try:
                            count = os.write(fd, line)
                        except BlockingIOError:
                            pass  # A busy pipe drops the whole frame. Never retry PCM.
                        else:
                            if count != len(line):
                                raise OSError("Incomplete voice frame")
            else:
                # Escaped chat text can exceed PIPE_BUF. Complete this line in
                # order, without holding the UI lock or interleaving any frames.
                remaining = memoryview(line)
                while remaining:
                    if closed.is_set() or failed.is_set():
                        return
                    left = queued + CONTROL_LIMIT_NS - time.monotonic_ns()
                    if left <= 0:
                        raise TimeoutError("Helper input stalled")
                    try:
                        count = os.write(fd, remaining)
                    except BlockingIOError:
                        poller.poll(min(20, (left + 999_999) // 1_000_000))
                    else:
                        if count <= 0:
                            raise OSError("Helper input closed")
                        remaining = remaining[count:]
                del remaining
            del command, line


class Voice:
    """One authenticated chat peer. A fresh audio instance per accepted call.

    The factory returns a nonblocking start/stop/mute/receive/capture adapter.
    capture() returns one fresh 20 ms frame, None, or raises on audio failure.
    A control-send failure propagates to the app, which stops the helper.
    """

    def __init__(self, endpoint, peer, factory, previous_sessions):
        self.endpoint = endpoint
        self.peer = peer
        self.factory = factory
        self.previous_sessions = previous_sessions
        self.finished = deque(maxlen=32)
        self.foreground = False
        self.session = ""
        self.call = 0
        self.state = "waiting"
        self.problem = ""
        self.audio = None
        self.muted = False
        self.pending_mute = None
        self.sequence = -1
        self.silent = False
        self.received_at = 0
        # The core negotiates for up to five seconds.
        self.deadline = time.monotonic() + 7

    def _send(self, kind, **extra):
        command = {"type": "voice_" + kind, "session": self.session, **extra}
        if kind != "call":
            command["call"] = self.call
        self.endpoint.send(command)

    def _release(self):
        # Invalidate first. No late callback can use the next call's adapter.
        audio, self.audio = self.audio, None
        self.pending_mute = None
        self.muted = False
        self.sequence = -1
        self.silent = False
        self.endpoint.discard_audio()
        if audio is not None:
            audio.stop()

    def close(self):
        if self.session:
            self.previous_sessions.append(self.session)
        self.state = "closed"
        self.session = self.peer = ""
        self.call = 0
        self._release()

    def focus(self, foreground):
        self.foreground = foreground
        if not foreground:
            self.end()

    def _authorized(self):
        # Linux uses existing device ACLs. This passive check cannot show a
        # dialog, start capture, or choose a different route.
        check = getattr(self.factory, "check_permission", None)
        try:
            if check:
                check()
        except OSError:
            self._audio_error()
            return False
        return True

    def place(self):
        if self.state == "ready" and self.foreground and self._authorized():
            self.problem = ""
            self.state = "requesting"
            self.deadline = time.monotonic() + ACK_TIMEOUT
            self._send("call")

    def answer(self):
        if self.state == "ringing" and self.foreground and self._authorized():
            self.state = "answering"
            self.deadline = time.monotonic() + ACK_TIMEOUT
            self._send("accept")

    def end(self):
        if self.state == "requesting":
            # The core assigns the ID in dialing. Cancel as soon as we have it.
            self.state = "cancelling"
        elif self.state in ("ringing", "dialing", "answering", "active"):
            self.state = "ending"
            self.deadline = time.monotonic() + ACK_TIMEOUT
            self._release()
            self._send("end")

    def toggle_mute(self):
        if self.state != "active" or not self.foreground or self.pending_mute is not None:
            return
        self.pending_mute = not self.muted
        self.deadline = time.monotonic() + ACK_TIMEOUT
        if self.pending_mute and not self._mute(True):
            return
        self._send("mute", muted=self.pending_mute)

    def _mute(self, muted):
        if muted:
            self.endpoint.outbox.discard_audio()
        try:
            self.audio.mute(muted)
        except Exception:
            self._audio_error()
            return False
        self.muted = muted
        return True

    def _audio_error(self):
        self.problem = "Audio unavailable. Check the headset."
        self.end()

    def _active(self, muted):
        if self.state == "active":
            # Never resume on a delayed acknowledgement for an earlier mute.
            if self.pending_mute is muted:
                self.pending_mute = None
                if not muted:
                    self._mute(False)
            elif muted and not self.muted:
                self._mute(True)
            return
        if self.state not in ("dialing", "answering") or not self.foreground:
            self.end()
            return
        self.state = "active"
        self.muted = muted
        self.received_at = time.monotonic()
        self.endpoint.discard_audio()
        try:
            self.audio = self.factory()
            self.audio.mute(muted)
            self.audio.start()
        except Exception:
            self._audio_error()

    def event(self, event):
        if self.state == "closed":
            return
        session, call = event.get("session"), event.get("call")
        if session in self.previous_sessions or (self.session and self.session != session):
            return
        if event["type"] == "voice_frame":
            if (self.state == "active" and self.foreground and type(call) is int
                    and call == self.call and session == self.session):
                self._receive(event)
            return
        if event.get("peer") != self.peer:
            return
        state, muted = event.get("state"), event.get("muted")
        if (not isinstance(session, str) or not re.fullmatch("[a-f0-9]{16}", session)
                or type(muted) is not bool or type(call) is not int or not 0 <= call <= 2147483647
                or state not in ("ready", "unavailable", "dialing", "ringing", "active", "ended")
                or (call == 0) != (state in ("ready", "unavailable"))):
            raise ValueError("Invalid voice event")
        if state == "unavailable":
            self.session = session
            self._release()
            self.call = 0
            self.state = state
        elif state == "ready":
            if self.state in ("waiting", "ended") or not self.session:
                self.session = session
                self.state = state
        elif not self.session or self.state == "unavailable" or call in self.finished:
            return
        elif self.call and call != self.call:
            return
        elif state == "ended":
            if self.call or self.state in ("requesting", "cancelling"):
                self._release()
                self.finished.append(call)
                self.call = 0
                self.state = "ended"
        elif state in ("dialing", "ringing") and not self.call:
            # Incoming ringing can win a race with a local Call. It always
            # requires its own Answer, even when the user just pressed Call.
            cancel = self.state == "cancelling" or not self.foreground
            if state == "dialing" and self.state not in ("requesting", "cancelling"):
                cancel = True
            self.problem = ""
            self.call = call
            self.state = state
            self.deadline = time.monotonic() + 26
            if cancel:
                self.end()
        elif state == "active" and self.call == call:
            self._active(muted)

    def _receive(self, frame):
        seq, data = frame.get("seq"), frame.get("data")
        if type(seq) is not int or seq <= self.sequence or not isinstance(data, str) or len(data) != 856:
            return
        try:
            pcm = base64.b64decode(data, validate=True)
        except ValueError:
            return
        if len(pcm) == FRAME_BYTES:
            expires = frame.get("expires_ns")
            if "expires_ns" in frame and not fresh(expires, time.monotonic_ns()):
                return
            try:
                if expires is not None and hasattr(type(self.audio), "receive_before"):
                    self.audio.receive_before(pcm, expires)
                else:
                    self.audio.receive(pcm)
                self.sequence = seq
                self.received_at = time.monotonic()
                self.silent = False
            except Exception:
                self._audio_error()

    def tick(self):
        if time.monotonic() >= self.deadline:
            if self.state == "waiting":
                self.state = "unavailable"
            elif self.state in ("dialing", "ringing"):
                self.end()
            elif self.state in ("requesting", "cancelling", "answering", "ending") or self.pending_mute is not None:
                self._release()
                raise OSError("Voice control timeout")
        if self.state == "active" and self.foreground:
            self.silent = time.monotonic() - self.received_at >= 5
            try:
                before = time.monotonic_ns()
                pcm = self.audio.capture()
                if pcm is not None and (not isinstance(pcm, bytes) or len(pcm) != FRAME_BYTES):
                    raise ValueError
            except Exception:
                self._audio_error()
                return
            if pcm is not None and not self.muted:
                captured = getattr(self.audio, "capture_ns", before)
                now = time.monotonic_ns()
                if type(captured) is int and 0 <= now - captured < CAPTURE_LIMIT_NS:
                    self._send("frame", data=base64.b64encode(pcm).decode("ascii"),
                               expires_ns=captured + CAPTURE_LIMIT_NS)
