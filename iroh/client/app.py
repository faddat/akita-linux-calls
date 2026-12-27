#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Iroh touch dialer. The standalone entry point runs the virtual lab."""

import argparse
from pathlib import Path
import signal
import sys
import time

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk  # noqa: E402

from session import Session, Transport, transport_command  # noqa: E402
from voice import Voice  # noqa: E402


def label(text, style, align=0.5):
    widget = Gtk.Label(label=text, xalign=align)
    widget.get_style_context().add_class(style)
    return widget


def button(text, style, callback, icon=None):
    widget = Gtk.Button(label=text)
    widget.get_style_context().add_class(style)
    if icon:
        widget.set_image(Gtk.Image.new_from_icon_name(icon, Gtk.IconSize.BUTTON))
        widget.set_always_show_image(True)
    widget.connect("clicked", callback)
    return widget


class Dialer(Gtk.Application):
    def __init__(self, peer, command, *, voice_factory=Voice, lan=None):
        if lan:
            # Never forward a newly confirmed pairing to an older peer's window.
            from gi.repository import Gio
            super().__init__(application_id="org.akita.IrohCalls.Lan", flags=Gio.ApplicationFlags.NON_UNIQUE)
        else:
            super().__init__(application_id="org.akita.IrohCalls")
        self.lan = lan
        self.voice_factory = voice_factory
        self.peer = peer
        self.other = "LAN peer" if lan else ("Bob" if peer == 1 else "Alice")
        self.command = command
        self.window = self.session = self.transport = self.last_state = None
        self.watch = 0
        self.closing = False

    def do_activate(self):
        if self.window:
            self.window.present()
            return
        self.window = Gtk.ApplicationWindow(application=self, title="Iroh Calls")
        self.window.set_decorated(False)
        self.window.set_default_size(360, 660)
        self.window.set_size_request(320, 520)
        provider = Gtk.CssProvider()
        provider.load_from_path(str(Path(__file__).with_name("style.css")))
        Gtk.StyleContext.add_provider_for_screen(
            Gdk.Screen.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )

        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.window.add(scroller)
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        outer.set_border_width(20)
        scroller.add(outer)

        header = Gtk.Box(spacing=10)
        header.pack_start(label("Iroh Calls", "headline", 0), True, True, 0)
        local_name = "ALICE" if self.peer == 1 else "BOB"
        badge = f"USB  /  {self.lan.card}" if self.lan else f"LAB  /  {local_name}"
        header.pack_start(label(badge, "badge"), False, False, 0)
        self.mute = button("Mute", "mute", lambda _: self.session.toggle_mute())
        self.mute.set_tooltip_text("Send silence. The USB microphone stays open." if self.lan
                                   else "Send silence. Virtual capture stays open.")
        header.pack_end(self.mute, False, False, 0)
        outer.pack_start(header, False, False, 0)

        main = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=7)
        main.set_valign(Gtk.Align.CENTER)
        self.avatar = label(self.lan.peer_id[:2].upper() if self.lan else self.other[0], "avatar")
        self.avatar.set_halign(Gtk.Align.CENTER)
        self.avatar.set_margin_bottom(15)
        main.pack_start(self.avatar, False, False, 0)
        main.pack_start(label(self.other, "contact"), False, False, 0)
        subtitle = str(self.lan.peer_addr) if self.lan else f"Lab peer 0{3 - self.peer}"
        main.pack_start(label(subtitle, "subtitle"), False, False, 0)
        if self.lan:
            main.pack_start(label(self.lan.display_id, "scope"), False, False, 0)
        self.status = label("", "status")
        self.status.set_margin_top(15)
        main.pack_start(self.status, False, False, 0)
        self.timer = label("", "timer")
        main.pack_start(self.timer, False, False, 0)
        outer.pack_start(main, True, True, 0)

        outer.pack_start(label("Peer to peer  ·  Opus", "meta"), False, False, 0)
        scope = label("Private LAN  ·  USB headset" if self.lan else "Isolated network  ·  virtual audio", "scope")
        scope.set_margin_bottom(14)
        outer.pack_start(scope, False, False, 0)
        # Match the lab's portrait controls, including Phosh's panel margins.
        actions = Gtk.Box(spacing=10, homogeneous=True)
        self.dial = button(f"Call {self.other}", "call", self.on_dial, "call-start-symbolic")
        self.answer = button("Answer", "call", lambda _: self.session.answer(), "call-start-symbolic")
        self.end = button("End call", "end", lambda _: self.session.hangup(), "call-stop-symbolic")
        for action in (self.dial, self.answer, self.end):
            actions.pack_start(action, True, True, 0)
        outer.pack_start(actions, False, False, 0)
        warning = label("No emergency service" if self.lan else "Test calls only  ·  No emergency service", "footnote")
        warning.set_margin_top(6)
        outer.pack_start(warning, False, False, 0)

        self.window.maximize()
        self.window.show_all()
        self.start_listener()
        GLib.timeout_add(250, self.tick)
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, self.quit)

    def start_listener(self):
        self.stop_listener()
        self.session = Session(self.send, self.voice_factory, GLib.idle_add, self.render)
        self.render()
        try:
            if self.lan:
                self.lan.verify()
            self.transport = Transport(self.command)
        except OSError:
            self.session.lost()
            return
        self.watch = GLib.io_add_watch(
            self.transport.fd, GLib.PRIORITY_DEFAULT,
            GLib.IO_IN | GLib.IO_ERR | GLib.IO_HUP, self.read
        )

    def send(self, kind, data):
        if self.lan and (kind == "connect" or (kind == "control" and data == "answer")):
            self.lan.verify()
        self.transport.send(kind, data)

    def read(self, _source, _condition):
        try:
            events = self.transport.read()
        except (OSError, EOFError, ValueError, RecursionError):
            self.watch = 0
            self.session.lost()
            return False
        for event in events:
            self.session.event(event)
        return True

    def stop_listener(self):
        if self.watch:
            GLib.source_remove(self.watch)
            self.watch = 0
        if self.transport:
            self.transport.close()
            self.transport = None

    def on_dial(self, _button):
        if self.session.state == "error":
            self.start_listener()
        else:
            self.session.call()

    def render(self):
        if self.closing:
            return
        state = self.session.state
        muted = self.session.muted
        self.status.set_text(self.session.status)
        self.window.set_name("muted" if muted else state)
        self.dial.set_visible(state in ("starting", "idle", "error"))
        self.dial.set_sensitive(state in ("idle", "error"))
        self.dial.set_label("Retry Iroh" if state == "error" else f"Call {self.other}")
        self.answer.set_visible(state == "incoming")
        self.end.set_visible(state not in ("starting", "idle", "error"))
        self.end.set_sensitive(state != "ending")
        self.end.set_label("Decline" if state == "incoming" else "End call")
        self.mute.set_visible(state == "active")
        self.mute.set_label("Unmute" if muted else "Mute")
        self.update_timer()
        if state != self.last_state:
            self.last_state = state
            print(f"AKITA_STATE {self.peer} {state}", flush=True)
        elif state == "active":
            print(f"AKITA_MUTE {self.peer} {int(muted)}", flush=True)

    def update_timer(self):
        elapsed = ""
        if self.session.state == "active":
            seconds = int(time.monotonic() - self.session.started)
            elapsed = f"{seconds // 60:02d}:{seconds % 60:02d}"
        if self.timer.get_text() != elapsed:
            self.timer.set_text(elapsed)

    def tick(self):
        self.session.tick()
        if self.session.state == "error" and self.transport:
            self.stop_listener()
        self.update_timer()
        return True

    def do_shutdown(self):
        self.closing = True
        if self.session:
            self.session.hangup()
        self.stop_listener()
        Gtk.Application.do_shutdown(self)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for option in ("binary", "key", "peer-id", "bind", "peer-addr"):
        parser.add_argument("--" + option, required=True)
    parser.add_argument("--lab-peer", type=int, choices=(1, 2), required=True)
    args = parser.parse_args()
    try:
        command = transport_command(**vars(args))
    except ValueError as exc:
        parser.error(str(exc))
    return Dialer(args.lab_peer, command).run([sys.argv[0]])


if __name__ == "__main__":
    raise SystemExit(main())
