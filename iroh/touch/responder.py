# SPDX-License-Identifier: GPL-2.0-only
"""Foreground synthetic-only Mac responder for one pinned handset."""

import asyncio
import time

from session import Session, Transport
from touch.synthetic import SyntheticVoice

LIMIT = 60


class Responder:
    """All I/O and session transitions except the codec run on the event loop."""

    def __init__(self, send, pcm, defer, *, clock=time.monotonic, report=print):
        self.clock = clock
        self.report = report
        self.session = Session(send, lambda submit, fail: SyntheticVoice(submit, fail, pcm),
                               defer, self.changed, clock)
        self.voice = None
        self.opened = False

    def changed(self):
        state = self.session.state
        if state == "active":
            self.voice = self.session.voice
            self.report("Paired. Sending and receiving synthetic speech for up to 60 seconds.")
        elif self.voice is not None:
            values = self.voice.stats()
            self.voice = None
            self.report(f"Mac submitted {values['tx_frames']} and received {values['rx_frames']} frames.")
        if state == "idle":
            self.opened = True
            self.report("Ready. On the 8a, open Iroh Check and tap Call Mac.")

    def event(self, event):
        self.session.event(event)
        if self.session.state == "incoming":
            # The transport checks the only permitted peer. This session has
            # no choice of backend and never opens a microphone or speaker.
            self.session.answer()

    def tick(self):
        self.session.tick()
        if self.session.state == "active" and self.clock() - self.session.started >= LIMIT:
            self.session.hangup()
        if self.session.state == "error":
            raise RuntimeError("USB helper stopped")


async def serve(argv, pcm, seconds, validate):
    loop = asyncio.get_running_loop()
    cutoff = loop.time() + seconds
    transport = Transport(argv)
    peer = Responder(transport.send, pcm, loop.call_soon_threadsafe,
                     report=lambda line: print(line, flush=True))
    link_error = asyncio.Event()

    def read():
        try:
            for message in transport.read():
                peer.event(message)
        except (EOFError, OSError, RuntimeError, ValueError, RecursionError):
            loop.remove_reader(transport.fd)
            link_error.set()

    async def watch_usb():
        while True:
            await asyncio.sleep(5)
            await asyncio.to_thread(validate)

    watch = asyncio.create_task(watch_usb())
    try:
        loop.add_reader(transport.fd, read)
        while loop.time() < cutoff:
            if link_error.is_set():
                raise RuntimeError("Iroh connection stopped")
            if watch.done():
                watch.result()
                raise RuntimeError("USB link check stopped")
            peer.tick()
            await asyncio.sleep(0.05)
        print("The USB test window has ended.", flush=True)
    finally:
        watch.cancel()
        loop.remove_reader(transport.fd)
        peer.session.hangup()
        transport.close()
        await asyncio.gather(watch, return_exceptions=True)
