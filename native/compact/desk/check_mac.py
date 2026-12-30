#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""A disposable Swift chat client and a real GTK window on one headless VM."""
import argparse
import base64
from contextlib import ExitStack
import os
from pathlib import Path
import resource
import secrets
import signal
import struct
import sys
import time

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / "native"), str(ROOT / "iroh/chat/tests/art")]
from compact.desk import mac_preview as mac  # noqa: E402
from apple_art import ApplePeer, Audio, disconnect  # noqa: E402


# Read a handful of known control colors from the disposable guest. A PPM
# frame is bounded by Monitor.capture. No GUI libraries or screen files.
HEADER = b"P6\n1080 2400\n255\n"
CONTROLS = {
    "welcome": ((49, 518, "80ebce"), (41, 245, "101922")),
    "new PIN": ((49, 518, "20313f"), (41, 245, "20313f")),
    "continue": ((49, 518, "80ebce"), (41, 245, "20313f")),
    "lock": ((34, 155, "000000"), (162, 562, "000000")),
    "unlock": ((34, 155, "000000"), (162, 562, "141414")),
    "chat icon": ((25, 123, "19334c"), (45, 115, "36b78f")),
    "start": ((228, 596, "5adead"), (48, 591, "5adead")),
    "show QR": ((48, 591, "0b1522"), (186, 440, "213950")),
    "preview connect": ((41, 308, "5adead"), (226, 308, "5adead"), (41, 262, "203044")),
    "request": ((48, 591, "ff848b"), (186, 440, "132338")),
    "message field": ((228, 596, "203044"), (48, 591, "0d1c2b")),
    # Sample the button away from its label. A letter in the draft can cover
    # any particular pixel in the text field.
    "send": ((237, 470, "5adead"), (237, 489, "5adead")),
    "answer": ((47, 128, "213950"), (171, 128, "5adead")),
}


def matches(frame, name):
    if len(frame) != len(HEADER) + 1080 * 2400 * 3 or not frame.startswith(HEADER):
        return False
    for x, y, expected in CONTROLS[name]:
        pos = len(HEADER) + (int(y * 3.75) * 1080 + int(x * 3.75)) * 3
        color = bytes.fromhex(expected)
        if any(abs(frame[pos + i] - component) > 4 for i, component in enumerate(color)):
            return False
    if name == "lock":
        # The clock moves with its digits. Reject the black start-up frame.
        strip = len(HEADER) + 1080 * 3 * 975
        return frame.count(b"\xff\xff\xff", strip, strip + 1080 * 3 * 390) > 400
    return True


class ScreenTimeout(Exception):
    """A known control name, safe to print."""


class Phone:
    """Drive only this test's child QEMU over the private QMP pipes."""

    def __init__(self, work, monitor, reader):
        self.work, self.monitor, self.reader = work, monitor, reader

    def wait_for(self, name, delay=.3):
        time.sleep(delay)
        until = time.monotonic() + 14
        while time.monotonic() < until:
            frame = self.monitor.capture(self.work, ppm=True)
            try:
                if matches(frame, name):
                    time.sleep(.2)  # Allow Phosh to finish its transition.
                    return
            finally:
                frame.clear()
            time.sleep(.4)
        raise ScreenTimeout(name)

    def move(self, x, y):
        # Logical positions on the portrait 1080 x 2400 fixture.
        self.monitor.request("input-send-event", events=[
            {"type": "abs", "data": {"axis": axis, "value": int(value * 32767)}}
            for axis, value in (("x", x / 288), ("y", y / 640))
        ])

    def button(self, down):
        self.monitor.request("input-send-event", events=[
            {"type": "btn", "data": {"button": "left", "down": down}}
        ])

    def tap(self, x, y, *, swipe_to=None):
        self.move(x, y)
        time.sleep(.08)
        self.button(True)
        time.sleep(.08)
        if swipe_to:
            tx, ty = swipe_to
            for i in range(1, 22):
                self.move(x + i * (tx - x) / 21, y + i * (ty - y) / 21)
                time.sleep(.014)
        self.button(False)
        time.sleep(.1)

    def read(self):
        frame = self.monitor.capture(self.work)
        try:
            return mac.decode(self.reader, frame, self.work)
        finally:
            frame.clear()

    def enroll(self, *, check_reader=True):
        self.wait_for("welcome", 3)
        if check_reader:
            mac.check(self.read() is None)
        pin = [secrets.randbelow(10) for _ in range(8)]
        self.tap(140, 518)
        for _ in range(2):
            self.wait_for("new PIN")
            for n in pin:
                if n:
                    self.tap(58 + 86 * ((n - 1) % 3), 245 + 66 * ((n - 1) // 3))
                else:
                    self.tap(144, 443)
            self.wait_for("continue")
            self.tap(142, 518)
        self.wait_for("lock", 4)
        self.tap(144, 530, swipe_to=(144, 91))
        self.wait_for("unlock", .75)
        for n in pin:
            if n:
                self.tap(75 + 69 * ((n - 1) % 3), 274 + 69 * ((n - 1) // 3))
            else:
                self.tap(144, 482)
        self.tap(144, 554)
        self.wait_for("chat icon", 2)

    def invite(self):
        self.tap(35, 111)  # Mobile Chat
        self.wait_for("start", 2)
        self.tap(140, 589)  # Start sharing
        self.wait_for("show QR", 1)
        self.tap(216, 441)  # Show QR
        self.move(284, 638)
        for _ in range(3):
            time.sleep(1)
            raw = self.read()
            if raw:
                return raw
        raise RuntimeError

    def reply(self, text):
        self.wait_for("message field", .6)
        self.tap(103, 599)
        time.sleep(1.4)
        for char in text:
            key = "spc" if char == " " else char
            self.monitor.request("send-key", keys=[{"type": "qcode", "data": key}], **{"hold-time": 65})
            time.sleep(.14)
        self.wait_for("send")
        self.tap(245, 481)


def pattern(factor):
    # Matches iroh/chat/linux/tests/synthetic_app.py.
    return base64.b64encode(struct.pack("<320h", *((i * factor % 511) - 255 for i in range(320)))).decode()


def media(call, seconds):
    outbound, incoming = pattern(97), pattern(83)
    start = next_frame = time.monotonic()
    received = sent = 0
    while (now := time.monotonic()) < start + seconds:
        if now >= next_frame:
            call.send("frame", data=outbound)
            sent += 1
            next_frame = now + .020
        event = call.peer.poll()
        if event is None:
            time.sleep(.003)
            continue
        call.receive(event, {incoming})
        received += 1
    mac.check(sent >= int(seconds * 16))
    return received


def hang_up(call):
    call.send("end")
    # A few frames can be in flight when the call ends.
    for _ in range(72):
        event = call.peer.event()
        if event.get("type") == "voice_frame":
            call.receive(event, {pattern(83)})
            continue
        mac.check(event.get("type") == "voice" and event.get("state") == "ended"
                  and type(event.get("call")) is int and event["call"] == call.call
                  and event.get("session") == call.session and event.get("peer") == call.other
                  and event.get("muted") is False)
        call.state("ready")
        call.seq = -1
        return
    raise RuntimeError


def calls(phone, call):
    call.send("call")
    call.state("dialing")
    phone.wait_for("answer", .6)
    phone.tap(205, 128)  # Answer
    call.state("active")
    mac.check(media(call, 1.5) >= 25)
    phone.tap(81, 129)  # Mute
    media(call, .5)  # Drain queued frames.
    mac.check(media(call, .55) == 0)
    phone.tap(81, 129)  # Resume
    mac.check(media(call, 1.25) >= 15)
    hang_up(call)
    print("Verified a synthetic call, phone mute and resume.", flush=True)
    time.sleep(1)
    phone.tap(241, 105)  # Call back
    call.state("ringing")
    call.send("accept")
    call.state("active")
    mac.check(media(call, 1.5) >= 20)
    hang_up(call)
    print("Verified the return call.", flush=True)


def exercise(phone, session, apple, voice):
    phone.enroll()
    raw = phone.invite()
    expected, _ = mac.host_chat.invite_guest.endpoint(raw.decode("ascii"), 1)
    local = session.share(raw)
    mac.check(expected != apple.id)
    print("The virtual phone unlocked. Read its local QR over a pipe.", flush=True)
    for accept in (False, True):
        apple.send("connect", invite=local)
        apple.expect("connecting", peer=expected)
        phone.wait_for("request", .9)
        phone.tap(208 if accept else 79, 590)
        if accept:
            apple.expect("connected", peer=expected)
        else:
            apple.expect("disconnected", reason="declined")
            time.sleep(.8)
    call = Audio(apple, expected, True) if voice else None
    apple.send("send", text="សួស្តី from the Mac", tag=1)
    apple.expect("delivered", tag=1)
    reply = "hello from the phone"
    phone.reply(reply)
    apple.expect("message", text=reply, peer=expected)
    print("Verified decline, accept, Khmer text delivery and a typed reply.", flush=True)
    if voice:
        time.sleep(1.4)
        calls(phone, call)
    apple.send("disconnect")
    disconnect(apple, call)
    apple.stop()
    mac.check(not session.done.is_set())


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mac.image_arguments(parser)
    parser.add_argument("tools", type=Path, help="Private output of build-mac.sh")
    parser.add_argument("--silent-calls", action="store_true")
    args = parser.parse_args(argv)
    mac.check_arguments(parser, args)
    if sys.platform != "darwin" or mac.preview.accelerator() != "hvf":
        parser.error("Run this UI test on an Apple silicon Mac")

    def interrupt(*_):
        raise KeyboardInterrupt

    os.umask(0o077)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    signal.signal(signal.SIGTERM, interrupt)
    signal.signal(signal.SIGALRM, interrupt)
    signal.alarm(180)
    try:
        reader = args.tools / "read-invite"
        client = args.tools / ("ApplePeerVoice" if args.silent_calls else "ApplePeerText")
        for path in (reader, client):
            mac.reader_path(path)
        print("Starting a disposable Manjaro phone. No physical devices or live audio.", flush=True)
        with mac.running(args.boot, args.pack, args.sha256, headless=True) as (work, monitor, session):
            print("Testing the compact keypad without an upload." if args.compact else
                  "The phone mounted the app pack. Testing the on-screen keypad.", flush=True)
            with ExitStack() as stack:
                apple = ApplePeer(stack, client, voice=args.silent_calls)
                exercise(Phone(work, monitor, reader), session, apple, args.silent_calls)
    except ScreenTimeout as error:
        sys.exit(f"Waiting for the virtual phone timed out at {error}. Check the image and layout.")
    except KeyboardInterrupt:
        sys.exit("Check interrupted or timed out.")
    except Exception:
        # Exceptions can include sensitive protocol values and local paths.
        sys.exit("Check failed. Verify the matching builds and retry on an idle Mac.")
    finally:
        signal.alarm(0)
    print("Chat closed and both test endpoints stopped.", flush=True)


if __name__ == "__main__":
    main()
