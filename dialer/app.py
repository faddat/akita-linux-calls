#!/usr/bin/env python3
"""Touch-first, locally scoped Baresip test dialer for GTK 3."""

from __future__ import annotations

import argparse
import sys
import threading
import time

from backend import Baresip, classify_line, peer_summary
from call_events import mute_event, registration_event, tls_event
from safety import (
    DEFAULT_HOST, DEFAULT_PORT, DialTargetError, configured_target, make_target,
    validate_account, validate_private_bind, validate_secret,
)


import gi
gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk, Gdk, Pango  # noqa: E402

CSS = b"""
* { font-family: 'Cantarell', sans-serif; }
window { background: #0a1619; color: #f1fbf7; }
scrolledwindow { background: transparent; border: none; }
window.dialog, .dialog { background: #102125; color: #f1f5f2; }
window.dialog button label { color: inherit; }
window.dialog checkbutton { min-height: 30px; }
window.dialog entry, .dialog entry { font-size: 15px; padding: 8px; }
label { color: #edf8f7; }
label.headline { font-size: 20px; font-weight: 700; }
label.badge { color: #80ddc2; border: 1px solid #24514a; border-radius: 14px; padding: 4px 10px; font-weight: 700; font-size: 11px; background: #13332f; }
label.muted { color: #a7b9bf; font-size: 13px; }
label.footnote { color: #96aeb5; font-size: 12px; }
label.meta { color: #c1d4d8; font-size: 14px; font-weight: 600; }
label.status { color: #60edbe; font-size: 17px; font-weight: 600; }
label.extension { color: #adbec4; font-size: 16px; }
label.contact { font-size: 34px; font-weight: 700; }
label.avatar { background-image: linear-gradient(to bottom right, #327c70, #14574d); color: #defff0; border: 5px solid #204843; border-radius: 62px; font-size: 44px; font-weight: 600; min-width: 102px; min-height: 102px; }
label.timer { color: #ecf9f6; font-family: 'Source Code Pro', monospace; font-size: 23px; font-weight: 500; min-height: 30px; }
label.smalltimer { color: #a7e9d3; font-family: monospace; font-size: 14px; }
.card { background: #122629; border: 1px solid #203b3d; border-radius: 17px; }
entry { background: #112125; color: #edf8f7; border: 1px solid #2a4547; border-radius: 14px; padding: 10px 14px; font-size: 20px; }
button { text-shadow: none; color: #f3faf7; background: #172b2e; background-image: none; box-shadow: none; outline: none; border: 1px solid #253d40; border-radius: 19px; font-weight: 600; font-size: 17px; min-height: 46px; padding: 4px 12px; }
button label { color: inherit; text-shadow: none; }
button:focus { outline-width: 0; box-shadow: none; }
button:active { background: #28504a; }
button.key { font-size: 23px; border-radius: 18px; min-height: 40px; }
button.call, button.answer { background: #57e0b2; border-color: #57e0b2; color: #082820; border-radius: 26px; min-height: 46px; }
button.call:active, button.answer:active { background: #3ac89e; }
button.small { font-size: 12px; min-height: 28px; padding: 3px 9px; }
button.silenced { background: #ffcc76; color: #351e00; border-color: #ffcc76; }
button.end { background: #f4555e; border-color: #f4555e; color: #1e0608; border-radius: 26px; min-height: 46px; }
button.end:active { background: #d23a45; }
button:disabled { color: #81999e; background: #17292d; border-color: #214044; }
"""


class Dialer(Gtk.Application):
    def __init__(self, lab_peer=None, low_data=False, virtual_password=None, lab_tls=False):
        super().__init__(application_id="org.akita.Calls")
        if lab_tls and (lab_peer not in (1, 2) or virtual_password):
            raise ValueError("TLS lab is for direct virtual peers only")
        self.lab_tls = lab_tls
        self.tls_events = set()
        self.tls_pending = False
        self.tls_revision = 0
        self.lab_peer = lab_peer
        self.low_data = low_data
        self.backend = Baresip(lambda line: GLib.idle_add(self.backend_line, line))
        self.state = "starting"
        self.registration = None
        self.mute_pending = False
        self.mute_revision = 0
        self.last_health = False
        self.setup_dialog = None
        self.call_started_at = None
        self.timer_label = None
        self.window = None
        self.endpoint = {
            "enabled": False, "host": DEFAULT_HOST, "port": str(DEFAULT_PORT),
            "bind": "127.0.0.1", "account": "akita-test", "auth_user": "", "auth_pass": "",
        }
        if lab_peer is not None:
            bind_host = f"10.77.0.{lab_peer}"
            peer_number = 2 if lab_peer == 1 else 1
            self.endpoint = {
                "enabled": True, "host": f"10.77.0.{peer_number}", "port": "5061" if lab_tls else "5060",
                "bind": bind_host, "account": f"100{lab_peer}", "auth_user": "", "auth_pass": "",
            }
            if virtual_password:
                self.endpoint.update(host="10.77.0.3", auth_user=f"100{lab_peer}", auth_pass=virtual_password)
        self.lab_extension = "1002" if lab_peer == 1 else "1001" if lab_peer == 2 else None
        self.endpoint_badge = None

    def do_activate(self):
        if self.window:
            self.window.present()
            return
        self.window = Gtk.ApplicationWindow(application=self, title="Akita Calls")
        self.window.set_decorated(False)
        self.window.set_default_size(360, 660)
        self.window.set_size_request(320, 520)
        self.window.set_resizable(True)
        self.window.set_focus_on_map(True)
        self.window.connect("delete-event", self.on_close)
        screen = Gdk.Screen.get_default()
        provider = Gtk.CssProvider()
        provider.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_screen(screen, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.set_shadow_type(Gtk.ShadowType.NONE)
        self.window.add(scroller)
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        outer.set_border_width(20 if self.lab_peer else 14)
        scroller.add(outer)

        self.build_content(outer)

    def build_content(self, outer):
        def label(text, style, *, align=0.5, limit=None):
            item = Gtk.Label(label=text, xalign=align)
            item.get_style_context().add_class(style)
            if limit:
                item.set_max_width_chars(limit)
                item.set_ellipsize(Pango.EllipsizeMode.END)
            return item

        def button(text, style, callback, icon=None):
            item = Gtk.Button(label=text)
            item.get_style_context().add_class(style)
            if icon:
                item.set_image(Gtk.Image.new_from_icon_name(icon, Gtk.IconSize.BUTTON))
                item.set_always_show_image(True)
            item.connect("clicked", callback)
            return item

        lab = self.lab_peer is not None and not self.endpoint["auth_user"]
        self.other = "Bob" if self.lab_peer == 1 else "Alice"
        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        header.pack_start(label("Akita Calls", "headline", align=0), True, True, 0)
        self.endpoint_badge = label(f"LAB  /  100{self.lab_peer}" if self.lab_peer else "LOCAL", "badge")
        header.pack_start(self.endpoint_badge, False, False, 0)
        self.setup_button = button("Endpoint", "small", self.open_endpoint_setup)
        self.mute_button = button("Mute", "small", self.on_mute)
        self.mute_button.set_tooltip_text("Silence outgoing audio. Capture stays open during the call.")
        header.pack_end(self.mute_button, False, False, 0)
        if not self.lab_peer:
            header.pack_end(self.setup_button, False, False, 0)
        outer.pack_start(header, False, False, 0)
        self.scope_label = label("Private extension on this device", "muted", align=0, limit=31)
        if self.lab_peer and not lab:
            media = "Opus 16 kbit/s" if self.low_data else "G.711"
            self.scope_label.set_text(f"Private PBX  ·  {media}")
        self.entry = Gtk.Entry()
        self.entry.set_placeholder_text("Extension or SIP address")
        self.entry.set_input_purpose(Gtk.InputPurpose.FREE_FORM)
        self.entry.set_max_length(128)
        self.entry.set_can_focus(not lab)
        self.entry.set_editable(not lab)
        self.entry.set_text(self.lab_extension or "")
        self.entry.connect("changed", self.on_entry_changed)

        self.status_label = label("Starting…", "status", align=0.5 if lab else 0, limit=24)
        self.peer_label = label("", "muted", align=0.5 if lab else 0, limit=30)
        self.timer_label = label("", "timer" if lab else "smalltimer")
        if lab:
            # Room for the longer display names and desktop scaling of a real mobile shell.
            main = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=7)
            main.set_valign(Gtk.Align.CENTER)
            main.set_vexpand(True)
            avatar = label(self.other[0], "avatar")
            avatar.set_halign(Gtk.Align.CENTER)
            avatar.set_margin_bottom(15)
            main.pack_start(avatar, False, False, 0)
            main.pack_start(label(self.other, "contact"), False, False, 0)
            main.pack_start(label(f"Extension {self.lab_extension}", "extension"), False, False, 0)
            self.status_label.set_margin_top(15)
            main.pack_start(self.status_label, False, False, 0)
            main.pack_start(self.timer_label, False, False, 0)
            outer.pack_start(main, True, True, 0)
            media = "Opus  ·  16 kbit/s target" if self.low_data else "G.711  ·  8 kHz"
            profile = "TLS + SRTP" if self.lab_tls else "Isolated SIP call"
            outer.pack_start(label(f"{profile}  ·  {media}", "meta"), False, False, 0)
            self.peer_label.set_margin_bottom(14)
            outer.pack_start(self.peer_label, False, False, 0)
        else:
            outer.pack_start(self.scope_label, False, False, 0)
            info = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
            info.get_style_context().add_class("card")
            inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
            inner.set_border_width(12)
            inner.pack_start(self.status_label, False, False, 0)
            inner.pack_start(self.peer_label, False, False, 0)
            info.pack_start(inner, True, True, 0)
            info.pack_end(self.timer_label, False, False, 12)
            outer.pack_start(info, False, False, 0)
            outer.pack_start(self.entry, False, False, 0)
            keypad = Gtk.Grid(row_spacing=7, column_spacing=7)
            keypad.set_column_homogeneous(True)
            keypad.set_row_homogeneous(True)
            for i, key in enumerate("123456789*0⌫"):
                item = Gtk.Button()
                if key == "⌫":
                    item.set_image(Gtk.Image.new_from_icon_name("edit-clear-symbolic", Gtk.IconSize.BUTTON))
                    item.set_always_show_image(True)
                    item.set_tooltip_text("Backspace")
                    item.get_accessible().set_name("Backspace")
                else:
                    item.set_label(key)
                item.get_style_context().add_class("key")
                item.connect("clicked", self.key_pressed, key)
                keypad.attach(item, i % 3, i // 3, 1, 1)
            outer.pack_start(keypad, True, True, 4)

        self.call_button = button(f"Call {self.other}" if lab else "Call extension", "call", self.on_dial, "call-start-symbolic")
        self.answer_button = button("Answer", "answer", self.on_answer, "call-start-symbolic")
        self.end_button = button("End call", "end", self.on_hangup, "call-stop-symbolic")
        actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        actions.set_homogeneous(True)
        actions.pack_start(self.call_button, True, True, 0)
        actions.pack_start(self.answer_button, True, True, 0)
        actions.pack_start(self.end_button, True, True, 0)
        outer.pack_start(actions, False, False, 0)
        warning = label("Test calls only  ·  No emergency service", "footnote")
        warning.set_margin_top(6)
        outer.pack_start(warning, False, False, 0)
        self.window.show_all()
        self.set_buttons()
        self.call_button.grab_focus()
        GLib.timeout_add_seconds(1, self.check_line)
        threading.Thread(target=self.start_backend, daemon=True).start()

    def start_backend(self):
        try:
            settings = self.endpoint
            if settings["enabled"]:
                self.backend.start(
                    bind_host=settings["bind"], server_host=settings["host"],
                    server_port=int(settings["port"]), account_user=settings["account"],
                    auth_user=settings["auth_user"], auth_pass=settings["auth_pass"],
                    lab_mode=self.lab_peer is not None, low_data=self.low_data, lab_tls=self.lab_tls,
                )
            else:
                self.backend.start(low_data=self.low_data)
            GLib.idle_add(self.line_started)
        except Exception as exc:
            GLib.idle_add(self.line_start_failed, str(exc))

    def line_start_failed(self, message):
        self.last_health = False
        self.registration = None
        return self.set_state("error", "Baresip unavailable", message)

    def line_started(self):
        self.last_health = True
        if self.state != "starting":
            return False
        if self.endpoint["auth_user"]:
            self.show_registration()
        elif self.endpoint["enabled"]:
            title = f"Lab peer {self.lab_peer} ready" if self.lab_peer else "Private SIP line ready"
            description = f"Paired extension {self.lab_extension} ready" if self.lab_peer else "Enter a SIP extension"
            self.set_state("idle", title, description)
        else:
            self.set_state("idle", "Local test line ready", "Enter an extension to dial")
        return False

    def check_line(self):
        if self.last_health and self.state != "starting" and not self.backend.running:
            self.last_health = False
            self.registration = None
            self.set_state("error", "SIP process stopped", "Restart the dialer" if self.lab_peer else "Open Endpoint to reconnect")
        return True

    def show_registration(self):
        if self.registration == "registered":
            hint = f"Call extension {self.lab_extension}" if self.lab_peer else "Enter an extension to dial"
            self.set_state("idle", "SIP registered", hint)
        elif self.registration == "failed":
            self.set_state("error", "Registration failed", "Check the endpoint and login")
        else:
            self.set_state("idle", "Registering…", "Waiting for the SIP server")

    def open_endpoint_setup(self, _button):
        if self.lab_peer is not None:
            return
        dialog = Gtk.Dialog(title="SIP endpoint", transient_for=self.window, modal=True)
        dialog.set_decorated(False)
        dialog.get_style_context().add_class("dialog")
        dialog.add_button("Cancel", Gtk.ResponseType.CANCEL)
        apply_button = dialog.add_button("Apply", Gtk.ResponseType.OK)
        apply_button.get_style_context().add_class("call")
        dialog.set_default_size(340, min(684, max(500, self.window.get_allocated_height() - 24)))
        dialog.set_size_request(320, 420)
        box = dialog.get_content_area()
        box.set_border_width(14)
        box.set_spacing(9)
        dialog_title = Gtk.Label(label="SIP endpoint", xalign=0)
        dialog_title.get_style_context().add_class("headline")
        box.pack_start(dialog_title, False, False, 0)
        enable = Gtk.CheckButton(label="Use a private SIP peer")
        enable.set_active(self.endpoint["enabled"])
        box.pack_start(enable, False, False, 0)
        low_data = Gtk.CheckButton(label="Low data · Opus only, 16 kbit/s")
        low_data.set_active(self.low_data)
        box.pack_start(low_data, False, False, 0)
        hint = Gtk.Label(
            label="Use a trusted network. Both ends need Opus for low-data calls.", xalign=0
        )
        hint.set_line_wrap(True)
        hint.set_max_width_chars(34)
        hint.get_style_context().add_class("muted")
        box.pack_start(hint, False, False, 0)

        grid = Gtk.Grid(row_spacing=10, column_spacing=12)
        grid.set_column_homogeneous(False)
        fields = (
            ("Remote host", "host", "10.77.0.2 or .local"),
            ("Remote port", "port", "5060"),
            ("This phone’s IP", "bind", "10.77.0.1"),
            ("SIP account", "account", "extension or login"),
            ("Auth user (optional)", "auth_user", ""),
            ("Password (optional)", "auth_pass", ""),
        )
        setup_fields = {}
        for row, (label, key, placeholder) in enumerate(fields):
            caption = Gtk.Label(label=label, xalign=0)
            entry = Gtk.Entry()
            caption.set_mnemonic_widget(entry)
            entry.get_accessible().set_name(label)
            entry.set_placeholder_text(placeholder)
            entry.set_text(self.endpoint[key])
            entry.set_width_chars(12)
            entry.set_hexpand(True)
            if key == "auth_pass":
                entry.set_visibility(False)
                entry.set_input_purpose(Gtk.InputPurpose.PASSWORD)
                entry.set_max_length(128)
            elif key == "port":
                entry.set_input_purpose(Gtk.InputPurpose.DIGITS)
                entry.set_max_length(5)
            else:
                entry.set_input_hints(Gtk.InputHints.NO_SPELLCHECK)
            grid.attach(caption, 0, row, 1, 1)
            grid.attach(entry, 1, row, 1, 1)
            setup_fields[key] = entry
        form_scroll = Gtk.ScrolledWindow()
        form_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        form_scroll.set_shadow_type(Gtk.ShadowType.NONE)
        form_scroll.add(grid)
        box.pack_start(form_scroll, True, True, 0)
        self.setup_dialog = dialog
        dialog.show_all()
        response = dialog.run()
        self.setup_dialog = None
        if response == Gtk.ResponseType.OK and self.state in ("idle", "error"):
            try:
                enabled = enable.get_active()
                settings = {key: entry.get_text() if key == "auth_pass" else entry.get_text().strip()
                            for key, entry in setup_fields.items()}
                if enabled:
                    make_target("1002", settings["host"], int(settings["port"]))
                    settings["bind"] = validate_private_bind(settings["bind"])
                    settings["account"] = validate_account(settings["account"], "SIP account")
                    if settings["auth_user"]:
                        settings["auth_user"] = validate_account(settings["auth_user"], "Auth user")
                        settings["auth_pass"] = validate_secret(settings["auth_pass"])
                        if not settings["auth_pass"]:
                            raise DialTargetError("Enter the account password, or clear the auth user.")
                    elif settings["auth_pass"]:
                        raise DialTargetError("Enter the auth user or clear the password.")
                else:
                    settings = dict(host=DEFAULT_HOST, port=str(DEFAULT_PORT), bind=DEFAULT_HOST,
                                    account="akita-test", auth_user="", auth_pass="")
                self.low_data = low_data.get_active()
                self.endpoint = {**settings, "enabled": enabled}
                self.registration = None
                dialog.destroy()
                self.endpoint_badge.set_text("SIP" if enabled else "LOCAL")
                scope = "Private peer" if enabled else "Loopback only"
                self.scope_label.set_text(scope + ("  ·  Opus 16 kbit/s" if self.low_data else "  ·  SIP"))
                self.call_button.set_label("Call extension" if enabled else "Call local extension")
                self.set_state("starting", "Restarting SIP line…", "Applying endpoint settings")
                threading.Thread(target=self.restart_backend, daemon=True).start()
            except (DialTargetError, ValueError) as exc:
                dialog.destroy()
                error = Gtk.MessageDialog(transient_for=self.window, modal=True,
                    message_type=Gtk.MessageType.ERROR, buttons=Gtk.ButtonsType.OK, text="Endpoint not applied")
                error.format_secondary_text(str(exc))
                error.run()
                error.destroy()
        else:
            dialog.destroy()

    def restart_backend(self):
        self.backend.close()
        self.start_backend()

    def key_pressed(self, _button, key):
        text = self.entry.get_text()
        if key == "⌫":
            self.entry.set_text(text[:-1])
        elif key == "*":
            self.entry.set_text(text + "*")
        else:
            self.entry.set_text(text + key)
        self.entry.set_position(-1)

    def on_dial(self, _button):
        if self.endpoint["auth_user"] and self.registration != "registered":
            return
        try:
            if self.lab_extension is not None:
                if self.entry.get_text().strip() != self.lab_extension:
                    raise DialTargetError(f"Lab mode can call only extension {self.lab_extension} on its paired VM.")
                uri = make_target(self.lab_extension, self.endpoint["host"], int(self.endpoint["port"]))
                if self.lab_tls:
                    uri += ";transport=tls"
            else:
                uri = configured_target(self.entry.get_text(), self.endpoint["host"], int(self.endpoint["port"]))
            self.backend.dial(uri)
            self.set_state("calling", "Calling lab peer…" if self.lab_peer else "Calling extension…", peer_summary(uri))
        except (DialTargetError, RuntimeError) as exc:
            self.set_state("error", "Call not started", str(exc))

    def on_answer(self, _button):
        try:
            self.backend.answer()
            self.set_state("answering", "Answering…", self.peer_label.get_text())
        except RuntimeError as exc:
            self.set_state("error", "Unable to answer", str(exc))

    def on_mute(self, _button):
        if self.state != "active" or self.mute_pending:
            return
        self.mute_pending = True
        self.mute_revision += 1
        self.mute_button.set_sensitive(False)
        self.mute_button.set_label("Wait…")
        try:
            self.backend.command("/mute")
        except RuntimeError:
            self.mute_timeout(self.mute_revision)
            return
        GLib.timeout_add_seconds(3, self.mute_timeout, self.mute_revision)

    def mute_timeout(self, revision):
        if self.state == "active" and self.mute_pending and self.mute_revision == revision:
            # The command toggles. Retrying could turn the outgoing audio back on.
            self.status_label.set_text("Mute unconfirmed")
            self.mute_button.set_label("Unknown")
        return False

    def on_hangup(self, _button):
        try:
            self.backend.hangup()
        except RuntimeError:
            pass
        self.set_state("ending", "Ending call…", self.peer_label.get_text())
        GLib.timeout_add_seconds(4, self.finish_hangup)

    def finish_hangup(self):
        if self.state == "ending":
            # Missing termination event must never silently imply that capture stopped.
            self.registration = None
            self.set_state("starting", "Closing audio…", "Resetting the line")
            threading.Thread(target=self.restart_backend, daemon=True).start()
        return False

    def on_entry_changed(self, _entry):
        self.set_buttons()

    def media_timeout(self, revision):
        if self.tls_pending and self.tls_revision == revision and self.state == "answering":
            self.on_hangup(None)
            self.status_label.set_text("Audio setup timed out")
        return False

    def media_verified(self):
        return {"fingerprint", "audio"} <= self.tls_events

    def backend_line(self, line):
        if self.lab_tls:
            event = tls_event(line)
            if event:
                print(f"AKITA_TLS {self.lab_peer} {event}", flush=True)
                if self.state in ("incoming", "calling", "ringing", "answering"):
                    self.tls_events.add(event)
                    if self.tls_pending and self.media_verified():
                        self.tls_pending = False
                        self.set_state("active", "Connected", "DTLS-SRTP")
                return
        if self.endpoint["auth_user"]:
            registration = registration_event(line, self.endpoint["account"], self.endpoint["host"])
            if registration is not None:
                self.registration = registration
                if self.state in ("idle", "error"):
                    self.show_registration()
                return
        muted = mute_event(line)
        if self.state == "active" and self.mute_pending and muted is not None:
            self.mute_pending = False
            self.mute_button.set_sensitive(True)
            self.mute_button.set_label("Unmute" if muted else "Mute")
            style = self.mute_button.get_style_context()
            (style.add_class if muted else style.remove_class)("silenced")
            self.status_label.set_text("Outgoing audio muted" if muted else "Connected")
            if self.lab_peer:
                print(f"AKITA_MUTE {self.lab_peer} {int(muted)}", flush=True)
            return
        state = classify_line(line)
        if state == "incoming":
            if self.setup_dialog:
                self.setup_dialog.response(Gtk.ResponseType.CANCEL)
            self.set_state("incoming", "Incoming call", peer_summary(line))
        elif state == "active":
            if self.lab_tls:
                if self.state not in ("incoming", "calling", "ringing", "answering"):
                    return
                # The SIP answer can precede the DTLS media handshake.
                if not self.media_verified():
                    if not self.tls_pending:
                        self.tls_pending = True
                        self.set_state("answering", "Connecting audio…", self.peer_label.get_text())
                        GLib.timeout_add_seconds(12, self.media_timeout, self.tls_revision)
                    return
            if self.state != "active":
                self.set_state("active", "Connected", peer_summary(line))
        elif state == "idle" and self.state in ("active", "incoming", "calling", "ringing", "answering", "ending"):
            if self.endpoint["auth_user"] and self.registration != "registered":
                self.show_registration()
                return
            title = f"Lab peer {self.lab_peer} ready" if self.lab_peer else (
                "Private SIP line ready" if self.endpoint["enabled"] else "Local test line ready"
            )
            description = f"Paired extension {self.lab_extension} ready" if self.lab_peer else title
            self.set_state("idle", "Call ended", description)
        elif state == "ringing" and self.state == "calling":
            self.set_state("ringing", "Ringing…", self.peer_label.get_text())

    def set_state(self, state, title, peer):
        previous = self.state
        self.state = state
        if self.lab_tls and state in ("calling", "incoming", "idle", "error", "ending", "starting"):
            self.tls_revision += 1
            self.tls_pending = False
            self.tls_events.clear()
        if self.lab_peer:
            # Lab confirmation uses only the state, never addresses or account data.
            event = "registering" if (state == "idle" and self.endpoint["auth_user"]
                                      and self.registration != "registered") else state
            print(f"AKITA_STATE {self.lab_peer} {event}", flush=True)
        if state == "active" and previous != "active":
            self.mute_pending = False
            self.mute_revision += 1
            self.mute_button.set_label("Mute")
            self.mute_button.set_sensitive(True)
            self.mute_button.get_style_context().remove_class("silenced")
            self.call_started_at = time.monotonic()
            self.update_call_timer()
            GLib.timeout_add_seconds(1, self.update_call_timer)
        elif state != "active":
            self.call_started_at = None
            if self.timer_label:
                self.timer_label.set_text("")
        if self.status_label:
            if self.lab_peer and not self.endpoint["auth_user"] and state != "error":
                if state == "idle" and title != "Call ended":
                    title = "Ready to call"
                peer = ("DTLS-SRTP  ·  Virtual audio" if self.lab_tls and state == "active"
                        else "Virtual audio on a private network")
            self.status_label.set_text(title)
            self.peer_label.set_text(peer)
            self.set_buttons()
        return False

    def update_call_timer(self):
        if self.state != "active" or self.call_started_at is None:
            return False
        seconds = int(time.monotonic() - self.call_started_at)
        if self.timer_label:
            self.timer_label.set_text(f"{seconds // 60:02d}:{seconds % 60:02d}")
        return True

    def set_buttons(self):
        ready = self.backend.running
        has_target = bool(self.entry.get_text().strip())
        idle = self.state in {"idle", "error", "starting"}
        self.call_button.set_visible(idle)
        self.answer_button.set_visible(self.state == "incoming")
        self.end_button.set_visible(not idle)
        self.end_button.set_label("Decline" if self.state == "incoming" else "End call")
        self.mute_button.set_visible(self.state == "active")
        self.setup_button.set_visible(self.lab_peer is None and self.state != "active")
        self.setup_button.set_sensitive(self.state in {"idle", "error"})
        can_dial = not self.endpoint["auth_user"] or self.registration == "registered"
        if self.lab_extension:
            can_dial = can_dial and self.entry.get_text().strip() == self.lab_extension
        self.call_button.set_sensitive(ready and can_dial and has_target and self.state in ("idle", "error"))
        self.answer_button.set_sensitive(ready and self.state == "incoming")
        self.end_button.set_sensitive(ready and self.state in ("calling", "ringing", "answering", "active", "incoming"))

    def on_close(self, *_args):
        self.backend.close()
        return False


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Touch-first Baresip test dialer")
    parser.add_argument("--lab-peer", type=int, choices=(1, 2), metavar="{1,2}",
                        help="opt into the isolated 10.77.0.1/10.77.0.2 lab pair")
    parser.add_argument("--low-data", action="store_true", help="Use mono Opus with a 16 kbit/s payload target")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--tls", action="store_true", help="Direct virtual TLS and DTLS-SRTP profile")
    mode.add_argument("--registered", action="store_true", help="Use this virtual guest's one-run SIP account")
    args = parser.parse_args()
    if args.tls and args.lab_peer is None:
        parser.error("--tls requires --lab-peer")
    password = None
    if args.registered:
        if args.lab_peer is None:
            parser.error("--registered requires --lab-peer")
        from virtual_account import read_password
        password = read_password(args.lab_peer)
    app = Dialer(args.lab_peer, args.low_data, password, args.tls)
    raise SystemExit(app.run([sys.argv[0]]))
