# SPDX-License-Identifier: GPL-2.0-only
"""Guest-only, synthetic HFP ↔ Linux Voice Lab ↔ loopback mm-chat check."""

import base64
from contextlib import ExitStack
import math
import os
import struct
import tempfile
from time import monotonic, sleep


LOOPBACK = "127.0.0.1"
UPLINK = 430
DOWNLINK = 920


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def validate_local(model):
    """Check the full advertised destination before passing an invite back."""
    require(model.invite.startswith("mm1.") and len(model.invite) == 76, "invalid invite format")
    data = base64.b64decode(model.invite[4:], altchars=b"-_", validate=True)
    port = int.from_bytes(data[36:38], "big")
    require(len(data) == 54 and data[:32].hex() == model.own_id
            and data[32:36] == bytes((127, 0, 0, 1)) and port
            and model.addr == f"{LOOPBACK}:{port}", "unexpected endpoint")


def _power(frame, coefficient):
    # Goertzel energy at one frequency. Unknown transport delay changes phase.
    a = b = 0
    for x in frame:
        a, b = x + coefficient * a - b, a
    return a*a + b*b - coefficient*a*b


def directional(pcm, rate, wanted, unwanted):
    """Require many independent 20 ms windows with a dominant far-end tone."""
    size = rate // 50
    if len(pcm) % 2 or len(pcm) > 4 * rate:
        return False
    coeff = [2 * math.cos(math.tau * f / rate) for f in (wanted, unwanted)]
    blocks = len(pcm) // (2 * size)
    good = 0
    far = local = 0.0
    for i in range(blocks):
        frame = struct.unpack_from(f"<{size}h", pcm, i * 2 * size)
        energy = sum(x*x for x in frame)
        if energy < size * 100**2:
            continue
        signal, echo = (_power(frame, c) for c in coeff)
        far += signal
        local += echo
        if 2 * signal >= 0.40 * size * energy and signal > 6 * echo:
            good += 1
    return good >= 12 and 3 * good >= blocks and far > 8 * local


class Remote:
    """A paced synthetic peer with no hardware or filesystem access."""

    def __init__(self):
        # Five frames span exactly 92 periods. Never restart phase every 20 ms.
        self.wave = struct.pack("<1600h", *(round(9000 * math.sin(math.tau * DOWNLINK * i / 16000))
                                            for i in range(1600)))
        self.index = 0
        self.next = None
        self.muted = False
        self.buffer = bytearray()

    def start(self):
        self.next = monotonic()

    def stop(self):
        self.next = None
        self.buffer.clear()

    def mute(self, muted):
        self.muted = muted

    def capture(self):
        now = monotonic()
        if self.next is None or self.muted or now < self.next:
            return None
        self.next = max(self.next + 0.020, now + 0.010)
        offset = self.index * 640
        self.index = (self.index + 1) % 5
        return self.wave[offset:offset + 640]

    def receive(self, frame):
        self.buffer.extend(frame)
        del self.buffer[:-64000]

    def take(self):
        data = bytes(self.buffer)
        self.buffer.clear()
        return data


def _shutdown(endpoint):
    endpoint.stop()
    require(endpoint.process.wait(timeout=6) == 0, "unclean helper shutdown")


def exercise(factory, headset, helper, checkpoint):
    from lab_guard import in_guest
    require(in_guest() is True, "isolated guest required")

    import chat
    from voice_lab import Voice

    require(os.path.isabs(helper), "expected absolute helper path")
    quiet = (headset.transmitted, headset.received)
    with ExitStack() as stack:
        endpoints = []
        for _ in range(2):
            # Endpoint creates a 0700 mm-chat identity directory below this
            # root synchronously. Restore the guest environment immediately.
            root = stack.enter_context(tempfile.TemporaryDirectory(dir="/run", prefix="hfp-call-"))
            old = os.environ.get("XDG_STATE_HOME")
            try:
                os.environ["XDG_STATE_HOME"] = root
                endpoint = chat.Endpoint(helper, LOOPBACK, voice=True)
            finally:
                if old is None:
                    del os.environ["XDG_STATE_HOME"]
                else:
                    os.environ["XDG_STATE_HOME"] = old
            stack.callback(_shutdown, endpoint)
            endpoints.append(endpoint)
        models = [chat.Chat(ep.send, LOOPBACK) for ep in endpoints]
        gateway, caller = models
        voices = []
        closing = False

        def pump():
            headset.check()
            if quiet is not None:
                require(not headset.connected and quiet == (headset.transmitted, headset.received),
                        "unexpected SCO outside call")
            for i, ep in enumerate(endpoints):
                for event in ep.events():
                    kind = event["type"]
                    require(kind not in ("error", "stopped"), "helper failed")
                    if kind in ("voice", "voice_frame"):
                        # Closing the chat can retire its voice stream before
                        # the separate chat-disconnect notification arrives.
                        if closing and kind == "voice" and event.get("state") == "unavailable":
                            require(event.get("session") == voices[i].session and event.get("call") == 0
                                    and event.get("peer") == voices[i].peer, "unexpected teardown")
                            continue
                        require(voices and models[i].state == "connected", "unexpected voice event")
                        voices[i].event(event)
                    else:
                        if kind == "disconnected":
                            require(closing and event.get("reason") == "ended", "unexpected chat end")
                        models[i].event(event)
            for voice in voices:
                voice.tick()
                require(not voice.problem and voice.state != "unavailable", "voice unavailable")

        def wait(condition, timeout=9):
            end = monotonic() + timeout
            while True:
                pump()
                if condition():
                    return
                require(monotonic() < end, "call test timed out")
                sleep(0.005)

        def run_for(seconds):
            until = monotonic() + seconds
            def done():
                require(all(v.state == "active" for v in voices), "call interrupted")
                return monotonic() >= until
            wait(done, seconds + 2)

        wait(lambda: all(m.state == "ready" for m in models))
        for model in models:
            validate_local(model)
        require(gateway.own_id != caller.own_id and gateway.addr != caller.addr, "identical peers")
        for ep, peer, make in zip(endpoints, (caller, gateway), (factory, Remote)):
            voice = Voice(ep, peer.own_id, make, [])
            voice.focus(True)
            stack.callback(voice.close)
            voices.append(voice)

        caller.connect(gateway.invite)
        wait(lambda: gateway.state == "incoming" and caller.state == "connecting")
        require(gateway.peer == caller.own_id and caller.peer == gateway.own_id, "unexpected peer")
        gateway.respond(caller.own_id, True)
        wait(lambda: all(m.state == "connected" for m in models)
             and all(v.state == "ready" for v in voices))
        checkpoint("iroh-connected")

        local, other = voices

        def begin(dialer, listener, previous):
            nonlocal quiet
            dialer.place()
            wait(lambda: listener.state == "ringing" and dialer.state == "dialing")
            # Allow time to catch an early SCO open, even if it closes again.
            until = monotonic() + 0.15
            wait(lambda: monotonic() >= until)
            require(listener.state == "ringing" and dialer.state == "dialing"
                    and local.call == other.call > previous, "call mismatch")
            baseline = headset.received
            quiet = None
            listener.answer()
            wait(lambda: all(v.state == "active" for v in voices))
            if previous == 0:
                checkpoint("iroh-active")
            wait(lambda: headset.connected and headset.received > baseline
                 and other.audio is not None and other.audio.buffer, timeout=12)
            return local.call

        def hangup(ender):
            nonlocal quiet
            ender.end()
            wait(lambda: all(v.state == "ready" and v.audio is None for v in voices))
            wait(lambda: not headset.connected)
            quiet = (headset.transmitted, headset.received)

        def measure(muted):
            remote = other.audio
            run_for(0.50)  # Drain old SCO, resampling, jitter and pipe queues.
            headset.take()
            remote.take()
            tx, rx = headset.transmitted, headset.received
            run_for(1.20)
            require(headset.connected and headset.transmitted - tx >= 2400
                    and headset.received - rx >= 2400, "headset transport stalled")
            require(directional(headset.take(), 8000, DOWNLINK, UPLINK), "missing downlink")
            uplink = remote.take()
            if muted:
                require(not uplink, "uplink leaked through mute")
            else:
                require(directional(uplink, 16000, UPLINK, DOWNLINK), "missing uplink")

        first = begin(other, local, 0)
        measure(False)
        checkpoint("iroh-duplex")
        for muted, name in ((True, "iroh-muted"), (False, "iroh-resumed")):
            local.toggle_mute()
            wait(lambda: local.pending_mute is None and local.muted == muted)
            measure(muted)
            checkpoint(name)

        require(gateway.send("synthetic headset test"), "text submission failed")
        wait(lambda: not gateway.pending and caller.messages)
        sent, got = gateway.messages[-1], caller.messages[-1]
        require(sent.outgoing and sent.delivered and not got.outgoing and got.text == sent.text
                and got.tag == sent.tag and all(v.state == "active" for v in voices),
                "text delivery failed")
        checkpoint("iroh-text")

        hangup(local)
        begin(local, other, first)
        measure(False)
        hangup(other)
        checkpoint("iroh-return")

        closing = True
        gateway.disconnect()
        wait(lambda: all(m.state == "ready" for m in models))
    checkpoint("iroh-ended")
