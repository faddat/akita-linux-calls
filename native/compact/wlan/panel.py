#!/usr/bin/python3
# SPDX-License-Identifier: GPL-2.0-only
"""Touch controls for the optional compact handset Wi-Fi service."""

import os
from pathlib import Path
import resource
import signal
import sys
import threading

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))  # The launcher uses isolated Python.
import client  # noqa: E402

if __name__ == "__main__":
    if len(sys.argv) != 1 or not client.handset():
        raise SystemExit(1)
    os.umask(0o077)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    for variable in ("G_DBUS_DEBUG", "G_MESSAGES_DEBUG", "GTK_DEBUG", "WAYLAND_DEBUG"):
        os.environ.pop(variable, None)

import gi  # noqa: E402

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk, Pango  # noqa: E402


CSS = """
window, scrolledwindow, viewport { background: #0b1522; color: #ecf4f8; }
label { font-size: 15px; }
.title { font-size: 25px; font-weight: 700; }
.heading { font-size: 18px; font-weight: 600; }
.detail { font-size: 13px; color: #b6c9d8; }
.accent { font-size: 14px; font-weight: 600; color: #66e6b6; }
.problem { color: #ffcd93; }
.card { background: #152537; padding: 16px; border-radius: 18px; }
.logo {
    min-height: 108px;
    background-image: url('ICON_URI');
    background-repeat: no-repeat;
    background-size: 100px 100px;
    background-position: center;
}
button, entry {
    min-height: 46px; padding: 1px 13px;
    background: #192f43; color: #ecf4f8;
    box-shadow: none; text-shadow: none; border: 1px solid transparent;
    border-radius: 15px; font-weight: 600; font-size: 15px;
}
button:hover { background: #214057; }
button:active { background: #29536a; }
button:focus, entry:focus { border-color: #66e6b6; }
button label { color: inherit; }
button.primary { background: #5adead; color: #052720; }
button.primary:active { background: #3dbf97; }
button:disabled { background: #192938; color: #899eac; }
button.close { min-height: 40px; min-width: 40px; padding: 0; border-radius: 21px; }
button.close label { font-size: 24px; font-weight: 400; }
button.network { padding: 10px 13px; }
entry { background: #0b1522; border-color: #4e6b7e; }
spinner { color: #5adead; }
"""

BUSY = {
    "STATUS": "Checking Wi-Fi…",
    "ENABLE": "Turning on Wi-Fi…",
    "SCAN": "Looking for networks…",
    "JOIN": "Joining network…",
    "STOP": "Turning off Wi-Fi…",
}


def styled(widget, style):
    widget.get_style_context().add_class(style)
    return widget


def column(spacing=10):
    return Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=spacing)


def label(text, style="body", align=0):
    item = styled(Gtk.Label(label=text, xalign=align), style)
    item.set_line_wrap(True)
    item.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
    item.set_max_width_chars(28)
    return item


def button(text, callback, style="secondary"):
    item = styled(Gtk.Button(label=text), style)
    item.connect("clicked", lambda _: callback())
    return item


def row(left, right, equal=False):
    box = Gtk.Box(spacing=10, homogeneous=equal)
    box.pack_start(left, True, True, 0)
    box.pack_end(right, equal, equal, 0)
    return box


def card(title, body):
    box = styled(column(6), "card")
    box.add(label(title, "accent"))
    box.add(label(body))
    return box


def network_details(network):
    band = "5 GHz" if network.frequency >= 4900 else "2.4 GHz"
    return f"{network.strength}%  ·  {band}  ·  {network.mac}"


class Panel(Gtk.Application):
    def __init__(self):
        super().__init__(application_id="org.manjaro.MobileWifi")
        self.window = self.entry = self.pending = None
        self.view = client.View("ERROR")
        self.closed = False
        self.generation = 0

    def do_activate(self):
        if self.window:
            self.window.present()
            return
        self.window = Gtk.ApplicationWindow(application=self, title="Wi-Fi")
        self.window.set_decorated(False)
        self.window.set_default_size(360, 700)
        self.window.set_size_request(296, 320)
        css = Gtk.CssProvider()
        icon = (HERE / "org.manjaro.MobileWifi.svg").as_uri()
        css.load_from_data(CSS.replace("ICON_URI", icon).encode())
        Gtk.StyleContext.add_provider_for_screen(
            Gdk.Screen.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )
        shell = column(16)
        shell.set_border_width(16)
        self.window.add(shell)
        close = button("×", self.quit, "close")
        close.get_accessible().set_name("Close Wi-Fi")
        shell.pack_start(row(label("Wi-Fi", "title"), close), False, False, 0)
        self.body = column(12)
        shell.pack_start(self.body, True, True, 0)
        self.dispatch("STATUS")
        self.window.maximize()
        self.window.show_all()
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, self.quit)

    def do_shutdown(self):
        self.closed = True
        self.clear_entry()
        self.view = client.View("OFF")
        Gtk.Application.do_shutdown(self)

    def clear_entry(self):
        if self.entry is not None:
            self.entry.set_text("")
            self.entry = None

    def dispatch(self, action, selected=None, secret=None):
        if self.closed or self.pending:
            if secret is not None:
                secret.clear()
            return
        self.pending = action
        self.generation += 1
        generation = self.generation
        self.view = client.View("BUSY")
        self.render()

        def worker():
            result = client.perform(action, selected, secret)
            GLib.idle_add(self.finish, generation, result)

        threading.Thread(target=worker, daemon=True).start()

    def finish(self, generation, view):
        if self.closed or generation != self.generation or not self.pending:
            return False
        self.pending = None
        self.view = view
        self.render()
        if view.networks or view.state == "CONNECTED":
            GLib.timeout_add_seconds(45, self.expire, generation)
        return False

    def expire(self, generation):
        if not self.closed and generation == self.generation:
            if self.view.state == "CONNECTED":
                self.dispatch("STATUS")
            else:
                # Never discard a password mid-entry. Join rechecks this AP.
                self.view = client.View("ON")
                if self.entry is None:
                    self.render()
        return False

    def render(self, selected=None):
        self.clear_entry()
        for widget in self.body.get_children():
            widget.destroy()
        pane = Gtk.ScrolledWindow()
        pane.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        pane.set_shadow_type(Gtk.ShadowType.NONE)
        page = column(14)
        pane.add(page)
        self.body.pack_start(pane, True, True, 0)
        if self.pending:
            spinner = Gtk.Spinner()
            spinner.set_size_request(44, 44)
            spinner.set_margin_top(60)
            spinner.start()
            page.add(spinner)
            page.add(label(BUSY[self.pending], "heading", 0.5))
            if self.pending == "ENABLE":
                page.add(label("Startup can take about two minutes.", "detail", 0.5))
        elif selected is not None:
            self.ask_password(page, selected)
        elif self.view.state == "ON":
            self.choose(page)
        else:
            self.overview(page)
        self.body.show_all()

    def overview(self, page):
        logo = styled(column(), "logo")
        logo.set_margin_top(26)
        page.add(logo)
        if self.view.state == "OFF":
            page.add(label("Wi-Fi is off", "title", 0.5))
            page.add(label("Turn it on to see nearby networks.", "body", 0.5))
            page.add(card("This session only", "Choose a trusted WPA2 Personal network. "
                          "You’ll need the password again after you disconnect."))
            page.add(label("Wi-Fi stays on for up to 30 minutes, even if you close this window.",
                           "detail", 0.5))
            self.body.add(button("Turn on Wi-Fi", lambda: self.dispatch("ENABLE"), "primary"))
        elif self.view.state == "CONNECTED":
            page.add(label("Connected", "title", 0.5))
            page.add(label(self.view.address or "IPv4 address unavailable", "accent", 0.5))
            if not self.view.address:
                advice = "Tap Refresh address here to check for an IPv4 address before pairing."
            elif client.supports_direct_chat(self.view.address):
                advice = ("Choose Local network and tap Refresh or Refresh addresses. "
                          "Select this Wi-Fi address if it appears.")
            else:
                advice = ("Local network can’t use this address. For direct pairing, "
                          "connect both devices to a network that assigns private IPv4 addresses.")
            page.add(card("Mobile Chat", advice))
            page.add(button("Refresh address", lambda: self.dispatch("STATUS")))
            page.add(label("Wi-Fi turns off automatically 30 minutes after startup.", "detail", 0.5))
            self.body.add(button("Turn off Wi-Fi", lambda: self.dispatch("STOP")))
        else:
            page.add(label("Wi-Fi status unknown", "heading", 0.5))
            page.add(label("Wi-Fi may still be on. Check again or retry turning it off.",
                           "problem", 0.5))
            generation = self.generation

            def retry_stop():
                # A queued tap from an older error must not stop a later session.
                if self.generation == generation and self.view.state == "ERROR":
                    self.dispatch("STOP")

            self.body.add(button("Check again", lambda: self.dispatch("STATUS"), "primary"))
            self.body.add(button("Retry stop", retry_stop))

    def choose(self, page):
        page.add(row(label("Wi-Fi is on", "heading"), button("Scan", lambda: self.dispatch("SCAN"))))
        page.add(label("Choose a trusted WPA2 Personal network.", "detail"))
        if self.view.problem == "join":
            page.add(label("Couldn’t join. Check the network and password, then scan again.", "problem"))
        elif self.view.problem:
            page.add(label("Couldn’t read nearby networks. Wait a moment, then scan again.", "problem"))
        elif not self.view.networks:
            page.add(card("No recent networks", "Tap Scan to look for nearby networks."))
        for network in self.view.networks:
            details = column(4)
            details.add(label(network.name, "heading"))
            details.add(label(network_details(network), "detail"))
            choice = styled(Gtk.Button(), "network")
            choice.add(details)
            choice.connect("clicked", lambda _, ap=network: self.render(ap))
            page.add(choice)
        self.body.add(button("Turn off Wi-Fi", lambda: self.dispatch("STOP")))

    def ask_password(self, page, network):
        page.add(label(network.name, "heading"))
        page.add(label(network_details(network), "detail"))
        page.add(label("Wi-Fi password", "accent"))
        entry = self.entry = Gtk.Entry()
        entry.set_visibility(False)
        entry.set_input_purpose(Gtk.InputPurpose.PASSWORD)
        entry.set_input_hints(Gtk.InputHints.NO_SPELLCHECK | getattr(Gtk.InputHints, "PRIVATE", 0))
        entry.set_max_length(128)
        entry.get_accessible().set_name("Wi-Fi password")
        page.add(entry)
        page.add(label("Use 8–63 printable ASCII characters or 64 hexadecimal digits.", "detail"))
        page.add(label("This connection ends when you turn off Wi-Fi.", "detail"))
        join = button("Join", lambda: self.join(network, entry), "primary")
        join.set_sensitive(False)
        entry.connect("changed", lambda item: join.set_sensitive(client.valid_password(item.get_text())))
        self.body.add(row(button("Cancel", self.render), join, True))

    def join(self, network, entry):
        if self.entry is entry and client.valid_password(entry.get_text()):
            self.dispatch("JOIN", network, [entry.get_text()])


if __name__ == "__main__":
    raise SystemExit(Panel().run([sys.argv[0]]))
