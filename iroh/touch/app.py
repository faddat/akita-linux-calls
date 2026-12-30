# SPDX-License-Identifier: GPL-2.0-only
"""Iroh Check. The USB launcher provides a paired helper and synthetic speech."""

import math
from pathlib import Path
import signal
import sys
import time

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk  # noqa: E402
from session import Session, Transport  # noqa: E402


def meter_fraction(rms):
    """Linear normalized PCM RMS to a meter spanning -54 to 0 dBFS."""
    if not math.isfinite(rms) or rms <= 0:
        return 0.0
    return min(1.0, max(0.0, 1 + 20 * math.log10(rms) / 54))


class RoundTrip:
    """Observe Session's existing reliable heartbeat without adding traffic."""

    def __init__(self):
        self.pending = 0
        self.sent_at = self.measured_at = None
        self.ambiguous = False
        self.value = "—"

    def ping(self, now):
        self.pending += 1
        # Pongs have no IDs. Skip a whole overlapping group if replies lag.
        if self.pending == 1:
            self.sent_at = now
            self.ambiguous = False
        else:
            self.ambiguous = True

    def pong(self, now):
        if not self.pending:
            return
        self.pending -= 1
        if not self.ambiguous:
            ms = (now - self.sent_at) * 1000
            self.value = "<1 ms" if ms < 1 else f"{ms:.0f} ms"
            self.measured_at = now

    def display(self, now, live):
        if not live:
            return self.value
        if self.measured_at is not None and now - self.measured_at < 2 * Session.PING_INTERVAL:
            return self.value
        if self.pending and now - self.sent_at >= Session.PING_INTERVAL:
            return "Waiting for reply"
        return "Measuring…"


def label(text, style, align=0.5):
    widget = Gtk.Label(label=text, xalign=align)
    widget.get_style_context().add_class(style)
    return widget


def button(text, style, callback):
    widget = Gtk.Button(label=text)
    widget.get_style_context().add_class(style)
    widget.connect("clicked", callback)
    return widget


def row(left, right):
    box = Gtk.Box(spacing=8)
    box.pack_start(left, True, True, 0)
    box.pack_end(right, False, False, 0)
    return box


class Meter:
    def __init__(self, panel, name, style):
        self.caption = label(name, "caption", 0)
        self.count = label("", "count")
        self.bar = Gtk.ProgressBar()
        self.bar.get_style_context().add_class(style)
        self.bar.get_accessible().set_name(f"{name} speech level")
        panel.pack_start(row(self.caption, self.count), False, False, 0)
        panel.pack_start(self.bar, False, False, 0)

    def set(self, frames, level):
        count = "1 frame" if frames == 1 else f"{frames:,} frames"
        if self.count.get_text() != count:
            self.count.set_text(count)
        self.bar.set_fraction(meter_fraction(level))


class Check(Gtk.Application):
    def __init__(self, command, voice_factory, journal_peer, clock=time.monotonic):
        super().__init__(application_id="org.akita.IrohCheck")
        self.command = command
        self.voice_factory = voice_factory
        self.peer = journal_peer
        self.clock = clock
        self.window = self.transport = self.session = None
        self.last_state = self.audio = None
        self.watch = 0
        self.closing = False

    def do_activate(self):
        if self.window:
            self.window.present()
            return
        self.window = Gtk.ApplicationWindow(application=self, title="Iroh Check")
        self.window.set_decorated(False)
        self.window.set_default_size(360, 700)
        self.window.set_size_request(300, 340)
        css = Gtk.CssProvider()
        css.load_from_path(str(Path(__file__).with_name("style.css")))
        Gtk.StyleContext.add_provider_for_screen(
            Gdk.Screen.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )
        shell = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        shell.set_border_width(18)
        self.window.add(shell)

        header = Gtk.Box(spacing=10)
        header.pack_start(label("Iroh Check", "title", 0), False, False, 0)
        badge = label("USB", "badge")
        badge.set_valign(Gtk.Align.CENTER)
        header.pack_start(badge, False, False, 0)
        close = button("×", "close", lambda _: self.quit())
        close.get_accessible().set_name("Close Iroh Check")
        header.pack_end(close, False, False, 0)
        shell.pack_start(header, False, False, 0)

        # Keep the controls reachable even when Phosh leaves little height.
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_shadow_type(Gtk.ShadowType.NONE)
        shell.pack_start(scroll, True, True, 0)
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        scroll.add(body)
        contact = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=7)
        contact.set_valign(Gtk.Align.CENTER)
        contact.set_vexpand(True)
        avatar = label("M", "avatar")
        avatar.set_halign(Gtk.Align.CENTER)
        contact.pack_start(avatar, False, False, 0)
        contact.pack_start(label("Mac", "peer"), False, False, 0)
        line = Gtk.Box(spacing=12)
        line.set_halign(Gtk.Align.CENTER)
        self.status = label("", "status")
        self.timer = label("", "timer")
        line.pack_start(self.status, False, False, 0)
        line.pack_start(self.timer, False, False, 0)
        contact.pack_start(line, False, False, 0)
        body.pack_start(contact, True, True, 0)

        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        card.get_style_context().add_class("card")
        panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=7)
        panel.set_border_width(15)
        card.add(panel)
        heading = row(label("Synthetic speech", "heading", 0), label("OPUS", "codec"))
        heading.set_margin_bottom(3)
        panel.pack_start(heading, False, False, 0)
        self.tx = Meter(panel, "Sent", "sent")
        self.rx = Meter(panel, "Received", "received")
        self.link_title = label("USB round trip", "caption", 0)
        self.link_time = label("—", "latency")
        trip = row(self.link_title, self.link_time)
        trip.get_style_context().add_class("trip")
        panel.pack_start(trip, False, False, 0)
        body.pack_start(card, False, False, 0)

        shell.pack_start(label("No microphone or playback", "note"), False, False, 0)
        actions = Gtk.Box(spacing=10, homogeneous=True)
        self.dial = button("Call Mac", "call", self.on_dial)
        self.answer = button("Answer", "call", lambda _: self.session.answer())
        self.mute = button("Mute speech", "mute", lambda _: self.session.toggle_mute())
        self.end = button("End call", "end", lambda _: self.session.hangup())
        for action in (self.dial, self.answer, self.mute, self.end):
            actions.pack_start(action, True, True, 0)
        shell.pack_start(actions, False, False, 0)
        shell.pack_start(label("No emergency calls", "warning"), False, False, 0)
        self.window.maximize()
        self.window.show_all()
        self.listen()
        GLib.timeout_add(100, self.tick)
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, self.quit)

    def listen(self):
        self.stop_listener()
        self.session = Session(self.send, self.voice_factory, GLib.idle_add, self.render, self.clock)
        self.render()
        try:
            self.transport = Transport(self.command)
        except OSError:
            self.session.lost()
            return
        self.watch = GLib.io_add_watch(
            self.transport.fd, GLib.PRIORITY_DEFAULT,
            GLib.IO_IN | GLib.IO_ERR | GLib.IO_HUP, self.read
        )

    def stop_listener(self):
        if self.watch:
            GLib.source_remove(self.watch)
            self.watch = 0
        if self.transport:
            self.transport.close()
            self.transport = None

    def send(self, kind, data):
        self.transport.send(kind, data)
        if kind == "control" and data == "ping":
            self.round_trip.ping(self.clock())

    def read(self, _source, _condition):
        try:
            events = self.transport.read()
        except (EOFError, OSError, ValueError, RecursionError):
            self.watch = 0
            self.session.lost()
            return False
        for event in events:
            if (event.get("type") == "control" and event.get("data") == "pong"
                    and self.session.state in Session.LIVE):
                self.round_trip.pong(self.clock())
            self.session.event(event)
        return True

    def on_dial(self, _button):
        if self.session.state == "error":
            self.listen()
        else:
            self.session.call()

    def render(self):
        if self.closing:
            return
        state, muted = self.session.state, self.session.muted
        if state in ("starting", "calling", "waiting"):
            self.round_trip = RoundTrip()
            self.timer.set_text("")
            self.timer.hide()
            self.tx.set(0, 0)
            self.rx.set(0, 0)
        elif state == "active":
            self.audio = self.session.voice
        self.window.set_name("muted" if muted else state)
        self.status.set_text("Sending silence" if muted else self.session.status)
        initial = state in ("starting", "idle", "error")
        self.dial.set_visible(initial)
        self.dial.set_sensitive(state in ("idle", "error"))
        self.dial.set_label("Retry Iroh" if state == "error" else "Call Mac")
        self.answer.set_visible(state == "incoming")
        self.mute.set_visible(state == "active")
        self.mute.set_label("Unmute" if muted else "Mute speech")
        self.end.set_visible(not initial)
        self.end.set_sensitive(state != "ending")
        self.end.set_label("Decline" if state == "incoming" else
                           "Cancel" if state in ("calling", "waiting", "ringing") else "End call")
        self.refresh()
        if state != self.last_state:
            self.last_state = state
            print(f"AKITA_STATE {self.peer} {state}", flush=True)
        elif state == "active":
            print(f"AKITA_MUTE {self.peer} {int(muted)}", flush=True)

    def refresh(self):
        now = self.clock()
        live = self.session.state in Session.LIVE
        rtt = self.round_trip.display(now, live)
        if self.link_time.get_text() != rtt:
            self.link_time.set_text(rtt)
        self.link_title.set_text("Last round trip" if not live and rtt != "—" else "USB round trip")
        if self.audio is None:
            return
        active = self.session.state == "active"
        stats = self.audio.stats()
        seconds = max(0, int(now - self.session.started))
        elapsed = f"{seconds // 60:02d}:{seconds % 60:02d}"
        if self.timer.get_text() != elapsed:
            self.timer.set_text(elapsed)
            self.timer.show()
        fresh = stats.get("fresh", True)
        self.tx.set(stats["tx_frames"], stats["tx_level"] if active and not self.session.muted else 0)
        self.rx.set(stats["rx_frames"], stats["rx_level"] if active and fresh else 0)
        self.rx.caption.set_text("Waiting for data" if active and not fresh else "Received")
        # Session stops the worker before notifying us. Keep its final counts,
        # then let go of the worker and the synthetic clip.
        if not active:
            self.audio = None

    def tick(self):
        self.session.tick()
        if self.session.state == "error":
            self.stop_listener()
        elif self.session.state in Session.LIVE:
            self.refresh()
        return True

    def do_shutdown(self):
        self.closing = True
        if self.session:
            self.session.hangup()
        self.stop_listener()
        Gtk.Application.do_shutdown(self)


def run(command, voice_factory, journal_peer="phone"):
    """Open the synthetic USB screen using the launcher's prevalidated argv."""
    return Check(command, voice_factory, journal_peer).run([sys.argv[0]])
