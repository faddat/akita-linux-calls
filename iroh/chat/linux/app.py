#!/usr/bin/python3
# SPDX-License-Identifier: GPL-2.0-only
"""Manjaro Mobile Chat for GTK 3."""

import argparse
from collections import deque
import os
from pathlib import Path
import resource
import signal
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))  # The desktop launcher uses Python isolated mode.
import chat  # noqa: E402

# Only the compact two-phone virtual image includes this optional module.
preview_pair = None
if (HERE / "preview_pair.py").is_file():
    import preview_pair


def arguments():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--helper", default=chat.HELPER, metavar="ABS", help="Absolute path to mm-chat")
    parser.add_argument("--loopback", action="store_true", help="Offer only 127.0.0.1 for local tests")
    parser.add_argument("--voice", action="store_true", help="Enable local calls and offer optional relay test calls")
    parser.add_argument("--headset-card", type=int, metavar="N", help="USB ALSA card index for --voice")
    options = parser.parse_args()
    if not os.path.isabs(options.helper):
        parser.error("The helper path must be absolute")
    if options.headset_card is not None and (not options.voice or not 0 <= options.headset_card < 32):
        parser.error("--headset-card requires --voice and a card number from 0 to 31")
    return options


if __name__ == "__main__":
    options = arguments()

import gi  # noqa: E402

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Gdk, GdkPixbuf, GLib, Gtk, Pango  # noqa: E402


def styled(widget, style):
    widget.get_style_context().add_class(style)
    return widget


def column(spacing=10, style=None):
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=spacing)
    return styled(box, style) if style else box


def row(left, right, equal=False):
    box = Gtk.Box(spacing=8, homogeneous=equal)
    box.pack_start(left, True, True, 0)
    box.pack_end(right, equal, equal, 0)
    return box


def label(text, style="body", align=0, *, selectable=False):
    item = styled(Gtk.Label(label=text, xalign=align), style)
    item.set_line_wrap(True)
    item.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
    item.set_max_width_chars(28)
    item.set_selectable(selectable)
    return item


def button(text, callback, style="secondary"):
    item = styled(Gtk.Button(label=text), style)
    item.connect("clicked", lambda _: callback())
    return item


def opt_in(title):
    choice = Gtk.CheckButton()
    choice.add(label(title, "accent"))
    choice.set_size_request(-1, 44)
    choice.get_accessible().set_name(title)
    choice.set_active(False)
    return choice


def scroll(content):
    pane = Gtk.ScrolledWindow()
    pane.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
    pane.set_shadow_type(Gtk.ShadowType.NONE)
    pane.add(content)
    return pane


def private_input(widget):
    hints = Gtk.InputHints.NO_SPELLCHECK
    if hasattr(Gtk.InputHints, "PRIVATE"):
        hints |= Gtk.InputHints.PRIVATE
    widget.set_input_hints(hints)


def focus_composer(view, event):
    # If Squeekboard opens during a press, it can cover the pointer before
    # release. GTK then sends the next tap (including Send) to the editor.
    # Finish the first tap before requesting focus. Let GTK handle ordinary
    # editing, selections and secondary buttons once the keyboard is open.
    if event.button != 1 or view.has_focus():
        return False
    if event.type == Gdk.EventType.BUTTON_RELEASE:
        if 0 <= event.x < event.window.get_width() and 0 <= event.y < event.window.get_height():
            kind = view.get_window_type(event.window)
            x, y = view.window_to_buffer_coords(kind, int(event.x), int(event.y))
            _, position = view.get_iter_at_location(x, y)
            view.get_buffer().place_cursor(position)
            view.grab_focus()
    return True


class MobileChat(Gtk.Application):
    def __init__(self, options, *, audio_factory=None, audio_name="", relay_headset=False):
        lab = getattr(options, "voice", False) and audio_factory is not None
        super().__init__(application_id="org.manjaro.MobileChat.VoiceLab" if lab else "org.manjaro.MobileChat")
        self.options = options
        self.audio_factory = audio_factory if lab else None
        self.audio_name = audio_name
        self.voice = self.voice_box = self.voice_view = None
        self.previous_sessions = deque(maxlen=16)
        self.window = self.endpoint = self.chat = self.page = None
        self.exchange = self.exchange_button = None
        self.relay_setup = False
        self.relay_capable = lab and relay_headset is True and not options.loopback
        self.peer_capable = not options.loopback and (not lab or self.relay_capable)
        self.relay_option = self.peer_option = self.route_label = None
        self.relay_voice = False
        self.bubbles = {}

    def do_activate(self):
        if self.window:
            self.window.present()
            return
        self.window = Gtk.ApplicationWindow(application=self, title="Manjaro Mobile Chat")
        self.window.set_decorated(False)
        self.window.set_default_size(360, 700)
        self.window.set_size_request(288 if self.relay_capable else 296, 320)
        css = Gtk.CssProvider()
        css.load_from_path(str(HERE / "style.css"))
        Gtk.StyleContext.add_provider_for_screen(
            Gdk.Screen.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )
        shell = column()
        shell.set_border_width(16)
        self.window.add(shell)
        header = Gtk.Box(spacing=8)
        title = column(0)
        title.add(label("Mobile Chat", "title"))
        self.mode = label("", "mode")
        title.add(self.mode)
        header.pack_start(title, True, True, 0)
        self.action = button("Stop", self.top_action, "small")
        header.pack_start(self.action, False, False, 0)
        close = button("×", self.quit, "close")
        close.get_accessible().set_name("Close Mobile Chat")
        header.pack_end(close, False, False, 0)
        shell.pack_start(header, False, False, 0)
        self.notice = label("", "notice")
        shell.pack_start(self.notice, False, False, 0)
        self.body = column()
        shell.pack_start(self.body, True, True, 0)
        if self.audio_factory:
            self.window.connect("notify::is-active", self.focus_changed)
            self.window.connect("unmap", self.focus_changed)
        self.window.maximize()
        self.window.show_all()
        self.render()
        GLib.timeout_add(15 if self.audio_factory else 80, self.poll)
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, self.quit)

    def banner(self, text):
        self.notice.set_text(text)
        self.notice.set_visible(bool(text))

    def render(self):
        state = self.chat.state if self.chat else "setup"
        self.banner(self.chat.notice if self.chat else "")
        if state != self.page:
            if state != "connected":
                self.close_voice()
            self.end_exchange()
            self.exchange_button = None
            self.page = state
            self.bubbles.clear()
            self.entry = self.editor = self.stream = self.route_label = None
            mode = "Voice lab · LAN" if self.audio_factory else "Local network"
            if self.chat and self.chat.relay_mode:
                mode = "Relay · Test calls" if self.relay_voice else "Internet relay"
            elif self.chat and self.chat.peer_mode:
                mode = "Peer · Test calls" if self.relay_voice else "Internet · Peer"
            self.mode.set_text(mode)
            self.mode.set_visible(bool(self.chat))
            for widget in self.body.get_children():
                widget.destroy()
            self.action.set_visible(state not in ("setup", "closing", "incoming"))
            self.action.set_label("Stop" if state in ("starting", "ready") else
                                  "Disconnect" if state == "connected" else "Cancel")
            if state == "setup":
                self.setup()
            elif state == "ready":
                self.sharing()
            elif state == "connected":
                self.conversation()
            else:
                self.pending(state)
            self.body.show_all()
        if state == "connected":
            if self.route_label is not None:
                routes = {"checking": "Checking connection…", "direct": "Direct connection",
                          "relay": "Via Internet relay"}
                self.route_label.set_text(routes[self.chat.route])
            self.update_messages()

    def setup(self):
        view = column()
        if not self.options.loopback:
            local = Gtk.RadioButton.new_with_label_from_widget(None, "Local network")
            relay = Gtk.RadioButton.new_with_label_from_widget(local, "Internet relay")
            for option in (local, relay):
                option.set_mode(False)
                styled(option, "mode-choice")
            local.set_active(True)
            relay.connect("toggled", lambda option: self.setup_profile(view, option.get_active()))
            self.body.pack_start(row(local, relay, True), False, False, 0)
        self.body.pack_start(view, True, True, 0)
        self.setup_profile(view, False)

    def setup_hero(self):
        hero = column(10)
        hero.set_valign(Gtk.Align.CENTER)
        hero.set_vexpand(True)
        hero.pack_start(styled(Gtk.Box(), "logo"), False, False, 0)
        hero.pack_start(label("One-to-one chat", "headline", .5), False, False, 0)
        hero.pack_start(label("Chat with someone on the same private network.", align=.5), False, False, 0)
        if self.audio_factory:
            hero.add(label("Voice lab · " + self.audio_name, "accent", .5))
            consent = getattr(self.audio_factory, "consent", "Call or Answer allows audio once both people agree.")
            hero.add(label(f"{consent} Keep this window active. No emergency calls.", "hint", .5))
        return hero

    def relay_call_panel(self):
        panel = column(7, "voice")
        self.relay_option = opt_in("Allow test calls over relay")
        panel.add(self.relay_option)
        panel.add(label("This session only. Both people must opt in. "
                        "Calls use several MB per minute. Data charges may apply.", "hint"))
        panel.add(label(f"{self.audio_name}. Call or Answer allows microphone and playback after both agree. "
                        "Keep this window active. No emergency calls.", "hint"))
        return panel

    def reset_options(self, *, keep_widgets=False):
        self.relay_voice = False
        for option in (self.relay_option, self.peer_option):
            if option is not None:
                option.set_active(False)
        if not keep_widgets:
            self.relay_option = self.peer_option = None

    def setup_profile(self, view, relay):
        if self.page != "setup":
            return
        self.reset_options()
        self.relay_setup = relay
        self.banner("")
        for widget in view.get_children():
            widget.destroy()
        content = column(14)
        # Give the notices and opt-ins the logo's space on small screens.
        offer_calls = relay and self.relay_capable
        if not relay:
            content.pack_start(self.setup_hero(), True, True, 10)
        panel = column(10, "panel")
        if relay:
            panel.add(label("Public n0 relay", "heading"))
            if offer_calls:
                panel.add(label("Internet required. This development service can see your IP address, "
                                "endpoint ID, traffic timing and packet sizes."))
                panel.add(label("Messages and audio are encrypted end to end.", "accent"))
            else:
                panel.add(label("Both devices need Internet access."))
                panel.add(label("n0 can see your IP address, endpoint ID, message timing and traffic volume."))
                panel.add(label("Messages are encrypted end to end.", "accent"))

            if self.peer_capable:
                panel.add(label("Use only with people you trust. Both devices must enable this option. "
                                "After the inviter accepts, each peer can see the other’s public and local IP "
                                "addresses. Iroh may still use Internet relays.", "hint"))
                self.peer_option = opt_in("Try a direct connection")
                panel.add(self.peer_option)
            if offer_calls:
                call_panel = self.relay_call_panel()
            choice, direct = self.relay_option, self.peer_option

            def start_relay():
                # A button from a previous profile cannot consume a new opt-in.
                if self.relay_option is choice and self.peer_option is direct:
                    self.start(relay=True)

            primary = button("Start via relay", start_relay, "primary")

            def update_options(option):
                if self.peer_option is not option or self.relay_option is not choice:
                    return
                active = option.get_active()
                primary.set_label("Start with direct option" if active else "Start via relay")
                if choice is not None:
                    if choice.get_active():
                        choice.set_active(False)
                        self.banner("Connection option changed. Select calls again to allow them.")
                    title = "Allow Internet test calls" if active else "Allow test calls over relay"
                    choice.get_child().set_text(title)
                    choice.get_accessible().set_name(title)

            if direct is not None:
                direct.connect("toggled", update_options)
        elif addresses := chat.local_addresses(self.options.loopback):
            panel.add(row(label("Local address", "heading"), button("Refresh", self.refresh, "small")))
            chooser = Gtk.ComboBoxText()
            chooser.get_accessible().set_name("Local address")
            for address, name in addresses:
                chooser.append(address, f"{address}   ·   {name[:12]}")
            chooser.set_active(0)
            panel.add(chooser)
            primary = button("Start sharing", lambda: self.start(chooser.get_active_id()), "primary")
        else:
            panel.add(label("No local address", "heading"))
            panel.add(label("Join a private Wi-Fi or USB network, then refresh to try again."))
            primary = button("Refresh addresses", self.refresh, "primary")
        content.add(panel)
        if offer_calls:
            content.add(call_panel)
        content.add(label("Sharing runs while this window is open. Messages disappear when the chat ends.", "hint", .5))
        view.pack_start(scroll(content), True, True, 0)
        view.pack_end(primary, False, False, 0)
        view.show_all()

    def refresh(self):
        self.page = None
        self.render()

    def start(self, address=None, *, relay=False):
        if self.page != "setup" or self.endpoint or relay != self.relay_setup:
            return
        if (relay and (self.options.loopback or address is not None)) or (not relay and not address):
            return
        calls = (relay and self.relay_capable and self.relay_option is not None
                 and self.relay_option.get_active() is True)
        peer = (relay and self.peer_capable and self.peer_option is not None
                and self.peer_option.get_active() is True)
        # A failed launch also consumes both grants. A retry starts unchecked.
        self.reset_options(keep_widgets=True)
        try:
            if relay:
                modes = {"peer": True} if peer else {"relay": True}
                if calls:
                    modes["relay_voice"] = True
                self.endpoint = chat.Endpoint(self.options.helper, **modes)
            elif self.audio_factory:
                self.endpoint = chat.Endpoint(self.options.helper, address, voice=True)
            else:
                self.endpoint = chat.Endpoint(self.options.helper, address)
        except OSError:
            self.banner("Cannot start sharing. Check the app installation and private storage.")
            return
        self.relay_option = self.peer_option = None
        self.relay_voice = calls
        self.chat = chat.Chat(self.endpoint.send, address, relay=relay and not peer, peer=peer)
        self.render()

    def stop(self, notice=""):
        self.reset_options()
        self.close_voice()
        self.previous_sessions.clear()
        if self.endpoint:
            self.endpoint.stop()
            self.endpoint = None
        if self.chat:
            self.chat.clear()
            self.chat = None
        self.render()
        self.banner(notice)

    def top_action(self):
        if self.page in ("starting", "ready"):
            self.stop()
        elif self.chat:
            self.close_voice()
            self.perform(self.chat.disconnect)

    def perform(self, callback, *args):
        try:
            result = callback(*args)
        except OSError:
            self.stop("Sharing stopped. Try again.")
            return False
        except ValueError:
            self.banner("Check the invite. Both devices must use the same mode.")
            return False
        self.render()
        return result

    def poll(self):
        if not self.endpoint:
            return True
        try:
            changed = False
            if self.voice:
                self.voice.focus(self.foreground())
            for event in self.endpoint.events():
                if event.get("type") in ("voice", "voice_frame"):
                    if self.voice:
                        self.voice.event(event)
                    continue
                if self.voice and event.get("type") == "error" and event.get("code") == "invalid_command":
                    raise OSError
                self.chat.event(event)
                if self.chat.state == "stopped":
                    self.stop(self.chat.notice)
                    return True
                if self.page != self.chat.state:
                    self.render()
                    changed = False
                else:
                    changed = True
            if changed:
                self.render()
            if self.voice:
                self.voice.tick()
                self.render_voice()
            if self.exchange:
                self.poll_exchange()
            if self.chat and self.page == "starting":
                elapsed = time.monotonic() - self.chat.started
                if self.chat.internet and elapsed > 30:
                    self.stop(chat.ERRORS["relay_unavailable"])
                elif not self.chat.internet and elapsed > 15:
                    self.stop("Sharing did not start. Check the local address.")
        except OSError:
            self.stop("Call control failed. Sharing stopped.")
        except (ValueError, KeyError, TypeError, AttributeError):
            self.stop("Unexpected response. Check the helper version.")
        return True

    def copy(self, value, description):
        Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).set_text(value, -1)
        self.banner(description + " copied.")

    def paste(self):
        entry = self.entry
        previous = entry.get_text()

        def pasted(_clipboard, text, *_):
            if self.entry is not entry or entry.get_text() != previous:
                return
            try:
                entry.set_text(self.chat.parse_invite(text or ""))
            except ValueError:
                entry.set_text("")
                self.banner("Paste a full invite for the same mode.")
            else:
                self.banner("")

        Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).request_text(pasted)

    def end_exchange(self):
        if self.exchange is not None:
            self.exchange.close()
            self.exchange = None
            self.exchange_button.set_label("Exchange preview invites")

    def toggle_exchange(self):
        if self.exchange:
            self.end_exchange()
            self.banner("")
            return
        if self.page != "ready" or self.chat.internet or self.entry.get_text():
            return
        try:
            self.exchange = preview_pair.Exchange(self.chat)
        except (ValueError, OSError):
            self.banner("Check the private preview link and try again.")
            return
        self.exchange_button.set_label("Cancel exchange")
        self.banner("Tap Exchange preview invites on the other phone.")

    def poll_exchange(self):
        try:
            value = self.exchange.poll()
            if value is None:
                return
            invite = self.chat.parse_invite(value)
        except (ValueError, OSError):
            self.end_exchange()
            self.banner("Exchange stopped. Try again on both phones.")
            return
        self.end_exchange()
        if self.page == "ready" and not self.entry.get_text():
            self.entry.set_text(invite)
            self.banner("Invites exchanged. Tap Connect on one phone.")

    def invite_changed(self, entry, dial):
        dial.set_sensitive(bool(entry.get_text().strip()))
        if self.exchange_button is not None:
            if entry.get_text():
                self.end_exchange()
            self.exchange_button.set_sensitive(not entry.get_text())

    def sharing(self):
        page = column(14)
        if self.chat.peer_mode:
            address = "Relay available · " + self.chat.relay
        else:
            address = "Via " + self.chat.relay if self.chat.relay_mode else "Sharing on " + self.chat.addr
        page.add(label(address, "accent"))
        if self.chat.peer_mode:
            page.add(label("Both devices need “Try a direct connection” enabled.", "hint"))
        self.entry = entry = Gtk.Entry()

        def current(callback):
            # A long press can finish after a request or mode switch replaced
            # this form. Never use another form's invite, clipboard or QR.
            def invoke():
                if self.page == "ready" and self.entry is entry:
                    callback()

            return invoke

        connect = column(9, "panel")
        connect.add(row(label("Friend’s invite", "heading"), button("Paste", current(self.paste), "small")))
        entry.set_placeholder_text("Enter a private invite")
        entry.get_accessible().set_name("Friend’s invite")
        private_input(entry)
        connect.add(entry)
        dial = button("Connect", current(lambda: self.perform(self.chat.connect, entry.get_text())), "primary")
        dial.set_sensitive(False)
        entry.connect("changed", self.invite_changed, dial)
        entry.connect("activate", lambda _: dial.clicked() if dial.get_sensitive() else None)
        if not self.chat.internet and preview_pair is not None and preview_pair.available(self.chat):
            self.exchange_button = button("Exchange preview invites", current(self.toggle_exchange))
            connect.add(self.exchange_button)
        connect.add(dial)
        page.add(connect)
        own = column(9, "panel")
        own.add(label("Your invite", "heading"))
        own.add(label("Share privately with one person.", "hint"))
        own.add(label(self.chat.invite, "invite", selectable=True))
        copy = button("Copy invite", current(lambda: self.copy(self.chat.invite, "Invite")))
        if os.access(chat.QR, os.X_OK):
            qr = button("Show QR", current(lambda: self.toggle_qr(qr, picture)))
            own.add(row(copy, qr, True))
            picture = Gtk.Image()
            picture.set_no_show_all(True)
            own.add(picture)
        else:
            own.add(copy)
        page.add(own)
        self.add_id(page, "Your ID", self.chat.own_id)
        page.add(label("Compare full IDs with your friend over a separate trusted channel.", "hint"))
        self.body.pack_start(scroll(page), True, True, 0)

    def toggle_qr(self, toggle, picture):
        if picture.get_visible():
            picture.clear()
            picture.hide()
            toggle.set_label("Show QR")
            return
        try:
            data = chat.qr_png(self.chat.invite)
            loader = GdkPixbuf.PixbufLoader.new_with_type("png")
            loader.write(data)
            loader.close()
            picture.set_from_pixbuf(loader.get_pixbuf())
        except (OSError, ValueError, GLib.Error, subprocess.SubprocessError):
            self.banner("QR unavailable. Use Copy invite.")
            return
        picture.show()
        toggle.set_label("Hide QR")

    def add_id(self, panel, title, value):
        panel.add(row(label(title, "heading"), button("Copy", lambda: self.copy(value, title), "small")))
        panel.add(label(chat.grouped_id(value), "identity", selectable=True))

    def comparison(self):
        panel = column(8, "panel")
        self.add_id(panel, "Friend’s ID", self.chat.peer)
        self.add_id(panel, "Your ID", self.chat.own_id)
        return panel

    def pending(self, state):
        page = column(14)
        page.set_valign(Gtk.Align.CENTER)
        titles = {"starting": "Starting…", "dialing": "Connecting…", "connecting": "Waiting for your friend",
                  "incoming": "Chat request", "accepting": "Connecting…", "closing": "Disconnecting…"}
        if state != "incoming":
            spinner = Gtk.Spinner()
            spinner.start()
            page.add(spinner)
        page.add(label(titles[state], "headline", .5))
        if state in ("connecting", "incoming"):
            page.add(label("Compare both IDs with your friend over a separate trusted channel.", align=.5))
            if self.chat.peer_mode:
                page.add(label("After acceptance, both people can see each other’s public and local IP addresses.",
                               "hint", .5))
            page.add(self.comparison())
        self.body.pack_start(scroll(page), True, True, 0)
        if state == "incoming":
            peer = self.chat.peer
            decline = button("Decline", lambda: self.perform(self.chat.respond, peer, False), "danger")
            accept = button("Accept", lambda: self.perform(self.chat.respond, peer, True), "primary")
            self.body.pack_end(row(decline, accept, True), False, False, 0)

    def conversation(self):
        if self.chat.peer_mode:
            self.route_label = label("", "accent")
            self.body.pack_start(self.route_label, False, False, 0)
        if self.audio_factory and (not self.chat.internet or self.relay_voice):
            from voice_lab import Voice
            self.voice = Voice(self.endpoint, self.chat.peer, self.audio_factory, self.previous_sessions)
            self.voice.focus(self.foreground())
            self.voice_box = column(6, "voice")
            self.body.pack_start(self.voice_box, False, False, 0)
            self.render_voice()
        details = Gtk.Expander(label="Connected  ·  Compare IDs")
        details.add(self.comparison())
        self.body.pack_start(details, False, False, 0)
        self.stream = column(8)
        self.empty = label("Messages disappear when you disconnect. Delivered means the other device received them.",
                           "hint", .5)
        self.stream.pack_start(self.empty, False, False, 12)
        self.history = scroll(self.stream)
        self.body.pack_start(self.history, True, True, 0)
        self.limit = label("", "hint")
        self.limit.set_no_show_all(True)
        self.body.pack_start(self.limit, False, False, 0)
        self.editor = Gtk.TextView()
        self.editor.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self.editor.set_accepts_tab(False)
        self.editor.set_top_margin(10)
        self.editor.set_bottom_margin(10)
        self.editor.set_left_margin(10)
        self.editor.set_right_margin(10)
        self.editor.get_accessible().set_name("Message")
        private_input(self.editor)
        self.editor.connect("button-press-event", focus_composer)
        self.editor.connect("button-release-event", focus_composer)
        draft = styled(scroll(self.editor), "composer")
        draft.set_min_content_height(52)
        overlay = Gtk.Overlay()
        overlay.add(draft)
        self.placeholder = label("Message", "hint")
        self.placeholder.set_margin_start(12)
        self.placeholder.set_halign(Gtk.Align.START)
        self.placeholder.set_valign(Gtk.Align.CENTER)
        self.editor.connect("notify::has-focus", self.update_placeholder)
        overlay.add_overlay(self.placeholder)
        overlay.set_overlay_pass_through(self.placeholder, True)
        self.send_button = button("Send", self.send_text, "primary")
        # Keep the keyboard open between messages without losing tab access.
        self.send_button.set_focus_on_click(False)
        self.send_button.set_sensitive(False)
        self.editor.get_buffer().connect("changed", self.draft_changed)
        self.body.pack_end(row(overlay, self.send_button), False, False, 0)

    def foreground(self):
        return self.window.get_mapped() and self.window.is_active()

    def focus_changed(self, *_):
        if self.voice:
            try:
                self.voice.focus(self.foreground())
                self.render_voice()
            except OSError:
                self.stop("Call control failed. Sharing stopped.")

    def close_voice(self):
        if self.voice:
            self.voice.close()
            self.voice = self.voice_box = self.voice_view = None

    def render_voice(self):
        voice = self.voice
        snapshot = (voice.state, voice.call, voice.muted, voice.pending_mute, voice.foreground,
                    voice.problem, voice.silent)
        if self.voice_view == snapshot:
            return
        self.voice_view = snapshot
        box = self.voice_box
        for item in box.get_children():
            item.destroy()

        def action(text, method, style="small"):
            def invoke():
                if self.voice is not voice or self.voice_view is not snapshot:
                    return
                try:
                    voice.focus(self.foreground())
                    if voice.foreground:
                        method()
                    self.render_voice()
                except OSError:
                    self.stop("Call control failed. Sharing stopped.")

            return button(text, invoke, style)

        state = voice.state
        if state == "ready":
            box.add(row(label(voice.problem or self.audio_name, "hint"), action("Call", voice.place, "primary")))
        elif state in ("requesting", "dialing", "answering"):
            status = "Answering…" if state == "answering" else "Calling…"
            box.add(row(label(status, "accent"), action("Cancel", voice.end)))
        elif state == "ringing":
            box.add(label("Incoming call · " + self.audio_name, "accent"))
            box.add(row(action("Decline", voice.end), action("Answer", voice.answer, "primary"), True))
        elif state == "active":
            box.add(label("On call · " + ("Muted" if voice.muted else self.audio_name), "accent"))
            if voice.silent:
                box.add(label("No incoming audio · They may be muted", "hint"))
            mute = action("Unmute" if voice.muted else "Mute", voice.toggle_mute)
            mute.set_sensitive(voice.pending_mute is None)
            box.add(row(mute, action("End call", voice.end, "danger"), True))
        else:
            titles = {"waiting": "Checking voice support…", "unavailable": "Voice unavailable · Text chat only",
                      "ending": "Ending call…", "cancelling": "Cancelling…", "ended": "Call ended"}
            box.add(label(voice.problem or titles[state], "hint"))
        box.show_all()

    def update_placeholder(self, editor, *_):
        if self.editor is editor:
            self.placeholder.set_visible(not editor.has_focus() and editor.get_buffer().get_char_count() == 0)

    def draft_changed(self, buf):
        self.update_placeholder(self.editor)
        text = buf.get_text(*buf.get_bounds(), True) if buf.get_char_count() <= 8192 else None
        normalized = text.replace("\r\n", "\n") if text else text
        valid = chat.valid_text(normalized)
        self.send_button.set_sensitive(valid)
        warning = "Plain text only, up to 4,096 UTF-8 bytes." if not valid and (text is None or text.strip()) else ""
        self.limit.set_text(warning)
        self.limit.set_visible(bool(warning))

    def send_text(self):
        buf = self.editor.get_buffer()
        if self.perform(self.chat.send, buf.get_text(*buf.get_bounds(), True)):
            buf.set_text("")
            self.editor.grab_focus()

    def update_messages(self):
        messages = self.chat.messages
        self.empty.set_visible(not messages)
        adjustment = self.history.get_vadjustment()
        distance = adjustment.get_upper() - adjustment.get_page_size() - adjustment.get_value()
        follow = False
        for old in set(self.bubbles).difference(messages):
            self.bubbles.pop(old)[0].destroy()
        for message in messages:
            if message not in self.bubbles:
                outgoing = message.outgoing
                bubble = column(3, "outgoing" if outgoing else "incoming")
                bubble.set_halign(Gtk.Align.END if outgoing else Gtk.Align.START)
                bubble.set_margin_start(28 if outgoing else 0)
                bubble.set_margin_end(0 if outgoing else 28)
                bubble.add(label(message.text, "message", selectable=True))
                receipt = None
                if outgoing:
                    receipt = label("Sending…", "receipt", 1)
                    bubble.add(receipt)
                self.bubbles[message] = bubble, receipt
                self.stream.pack_start(bubble, False, False, 0)
                bubble.show_all()
                # Keep the reader's place when new messages arrive mid-scroll.
                follow = follow or outgoing or distance < 32
            _, receipt = self.bubbles[message]
            if receipt and message.delivered and receipt.get_text() != "Delivered":
                receipt.set_text("Delivered")
        if follow:
            GLib.idle_add(self.scroll_down, self.stream)

    def scroll_down(self, stream):
        if self.stream is stream:
            adj = self.history.get_vadjustment()
            adj.set_value(adj.get_upper() - adj.get_page_size())

    def do_shutdown(self):
        self.reset_options()
        self.close_voice()
        self.previous_sessions.clear()
        self.end_exchange()
        if self.endpoint:
            self.endpoint.stop()
            self.chat.clear()
        Gtk.Application.do_shutdown(self)


def run(options, *, audio_factory=None, audio_name=""):
    os.umask(0o077)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    relay_headset = False
    if options.voice:
        try:
            from voice_lab import supported
            if not supported(options.helper):
                raise SystemExit("Voice requires mm-chat built with the voice feature.")
            if audio_factory is None:
                from voice_alsa import headset
                audio_factory, audio_name = headset(options.headset_card)
                # Injected test audio and the silent preview stay local.
                relay_headset = True
        except ImportError:
            raise SystemExit("Install the optional Linux voice modules to use --voice.") from None
        except (OSError, ValueError):
            raise SystemExit("Connect one duplex USB headset or select its --headset-card number.") from None
    return MobileChat(options, audio_factory=audio_factory, audio_name=audio_name,
                      relay_headset=relay_headset).run([sys.argv[0]])


if __name__ == "__main__":
    raise SystemExit(run(options))
