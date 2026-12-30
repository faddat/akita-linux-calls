#!/usr/bin/python3
# SPDX-License-Identifier: GPL-2.0-only
"""Run under xvfb-run -a -s '-screen 0 360x720x24 -nolisten tcp' python3 -IB.

Exercise the real GTK setup screens. Never launch a helper or touch ALSA.
"""

from contextlib import ExitStack
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import time
from types import SimpleNamespace
from unittest.mock import Mock, call, patch


TITLE = "Allow test calls over relay"
START = "Start via relay"
DIRECT = "Try a direct connection"
START_DIRECT = "Start with direct option"
FRIEND = "cd" * 32
HELPER = "/unused/mm-chat"
CASES = {"Text": (False, False), "Silent": (True, False), "Headset": (True, True)}


def check(ok, message):
    if not ok:
        raise AssertionError(message)


def widgets(root):
    yield root
    if isinstance(root, Gtk.Container):
        for child in root.get_children():
            yield from widgets(child)


def settle():
    # Allow GTK to allocate replacements after the radio selection, banner
    # and scrollbar change. No external event loop or window manager needed.
    context = GLib.MainContext.default()
    for _ in range(20):
        for _ in range(16):
            if not context.iteration(False):
                break
        time.sleep(.005)


def bounds(widget, parent):
    xy = widget.translate_coordinates(parent, 0, 0)
    check(xy is not None and widget.get_mapped(), "Unmapped widget")
    return (*xy[-2:], widget.get_allocated_width(), widget.get_allocated_height())


def reachable(widget, window, name):
    """Require the entire widget to fit, using vertical scrolling if needed."""
    pane = widget.get_ancestor(Gtk.ScrolledWindow)
    if pane:
        content = pane.get_child().get_child()  # ScrolledWindow > Viewport > Box
        x, y, width, height = bounds(widget, content)
        vertical = pane.get_vadjustment()
        vertical.clamp_page(y, y + height)
        settle()
        top = vertical.get_value()
        check(0 <= x and x + width <= pane.get_hadjustment().get_page_size() + 1,
              f"Horizontal clipping in {name}")
        check(top <= y + 1 and y + height <= top + vertical.get_page_size() + 1,
              f"Cannot scroll to {name}")
        widget = pane
    x, y, width, height = bounds(widget, window)
    check(min(x, y) >= 0 and min(width, height) > 1 and
          x + width <= window.get_allocated_width() and y + height <= window.get_allocated_height(),
          f"Outside phone window: {name}")


def click(window, title):
    buttons = [w for w in widgets(window) if isinstance(w, Gtk.Button) and w.get_label() == title]
    check(len(buttons) == 1 and buttons[0].is_sensitive(), f"Missing or disabled: {title}")
    reachable(buttons[0], window, title)
    buttons[0].clicked()
    settle()


def checkbox(window, toggle, title):
    check(isinstance(toggle, Gtk.CheckButton) and toggle.get_child().get_text() == title,
          f"Missing checkbox: {title}")
    check(toggle.is_sensitive() and not toggle.get_active(), f"Consent must default off: {title}")
    check(toggle.get_allocated_height() >= 44, f"Checkbox tap target too small: {title}")
    reachable(toggle, window, title)
    return toggle


def choice(model, *, direct=False):
    window = model.window
    labels = [w for w in widgets(window) if isinstance(w, Gtk.Label)]
    for phrase in ("development service", "encrypted end to end", "Data charges", "Call or Answer"):
        notice = next((w for w in labels if phrase in w.get_text()), None)
        check(notice is not None, "Missing relay notice")
        reachable(notice, window, phrase)
    return checkbox(window, model.relay_option, "Allow Internet test calls" if direct else TITLE)


def peer_choice(model):
    disclosure = next((w for w in widgets(model.window) if isinstance(w, Gtk.Label)
                       and "public and local IP" in w.get_text()), None)
    check(disclosure is not None and "Internet relays" in disclosure.get_text(), "Missing direct disclosure")
    reachable(disclosure, model.window, "direct disclosure")
    return checkbox(model.window, model.peer_option, DIRECT)


def deliver(model, *events):
    endpoint = model.endpoint
    endpoint.events.return_value = events
    try:
        check(model.poll(), "Unexpected shutdown")
    finally:
        endpoint.events.return_value = ()
    settle()


def exercise_peer(model, endpoint, headset):
    window = model.window
    endpoint.reset_mock()
    if headset:
        choice(model).clicked()
    peer_choice(model).clicked()
    settle()
    if headset:
        choice(model, direct=True)  # A relay-only grant cannot move to peer mode.
    click(window, "Local network")
    check(model.peer_option is None, "Local retained the direct choice")
    click(window, "Internet relay")
    peer_choice(model).clicked()
    settle()
    options = {"peer": True}
    if headset:
        choice(model, direct=True).clicked()
        options["relay_voice"] = True
    endpoint.assert_not_called()
    endpoint.side_effect = OSError("simulated offline start")
    click(window, START_DIRECT)
    endpoint.assert_called_once_with(HELPER, **options)
    check(model.page == "setup" and model.endpoint is None, "Unexpected fallback")
    reachable(model.notice, window, "direct start failure")
    if headset:
        choice(model)
    peer_choice(model).clicked()
    settle()
    if headset:
        choice(model, direct=True).clicked()
    endpoint.side_effect = None
    click(window, START_DIRECT)
    endpoint.assert_called_with(HELPER, **options)
    check(endpoint.call_count == 2 and model.chat.peer_mode, "Incorrect peer start")
    deliver(model, dict(type="ready", id="ab" * 32, relay="node.example", profile="peer", invite="mmp1.fixture"),
            dict(type="incoming", peer=FRIEND))
    click(window, "Accept")
    deliver(model, dict(type="connected", peer=FRIEND))
    check(model.route_label.get_text() == "Checking connection…", "Missing initial route")
    for route, text in (("direct", "Direct connection"), ("relay", "Via Internet relay")):
        deliver(model, dict(type="path", peer=FRIEND, route=route))
        check(model.route_label.get_text() == text, "Incorrect displayed route")
        reachable(model.route_label, window, text)
        check(window.get_allocated_width() <= 360 and window.get_allocated_height() <= 720,
              "Connected window exceeds phone display")
    deliver(model, dict(type="disconnected", reason="ended"))
    check(model.route_label is None and not model.chat.route, "Disconnect retained route")
    click(window, "Stop")
    check(model.peer_option is None and not model.relay_voice, "Stop retained peer consent")
    click(window, "Internet relay")
    peer_choice(model)


def exercise(model, endpoint):
    window = model.window
    click(window, "Internet relay")
    toggle = choice(model)
    pane = toggle.get_ancestor(Gtk.ScrolledWindow)
    check(pane.get_vadjustment().get_upper() > pane.get_vadjustment().get_page_size(),
          "Small layout did not exercise scrolling")
    toggle.clicked()
    check(toggle.get_active(), "Cannot opt in")
    click(window, "Local network")
    check(model.relay_option is None and not model.relay_voice, "Local retained the relay choice")
    click(window, "Internet relay")
    toggle = choice(model)
    toggle.clicked()
    endpoint.assert_not_called()
    endpoint.side_effect = OSError("simulated offline start")
    click(window, START)
    endpoint.assert_called_once_with(HELPER, relay=True, relay_voice=True)
    check(model.page == "setup" and model.endpoint is None and not model.relay_voice, "Failed start retained consent")
    reachable(model.notice, window, "failure notice")
    choice(model)

    endpoint.side_effect = None
    click(window, START)
    check(endpoint.call_args_list[-1] == call(HELPER, relay=True) and not model.relay_voice,
          "Retry was not text only")
    click(window, "Stop")
    click(window, "Internet relay")
    choice(model).clicked()
    click(window, START)
    check(endpoint.call_count == 3 and model.relay_voice, "Unexpected voice start")
    endpoint.assert_called_with(HELPER, relay=True, relay_voice=True)
    click(window, "Stop")
    check(not model.relay_voice and model.relay_option is None, "Stop retained consent")
    click(window, "Internet relay")
    choice(model)


def main():
    # Use xvfb-run's disposable directory instead of the operator's profile.
    private = Path(os.environ.get("XAUTHORITY", "")).parent
    check(private.is_absolute() and private.name.startswith("xvfb-run.") and
          re.fullmatch(r":\d+(\.0)?", os.environ.get("DISPLAY", "")), "Use xvfb-run -a")
    for name in ("HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME",
                 "XDG_RUNTIME_DIR", "TMPDIR"):
        os.environ[name] = str(private)
    os.environ.update(GDK_BACKEND="x11", NO_AT_BRIDGE="1", GSETTINGS_BACKEND="memory",
                      GDK_SCALE="1", GDK_DPI_SCALE="1", GIO_USE_VFS="local", GTK_USE_PORTAL="0")
    # Each Gtk.Application has its own process, D-Bus registration and main
    # loop sources. Share only the disposable Xvfb display and environment.
    if len(sys.argv) == 1:
        for case in CASES:
            subprocess.run([sys.executable, "-IB", str(Path(__file__).resolve()), "--case", case],
                           stdin=subprocess.DEVNULL, check=True, timeout=60)
        print("PASS GTK relay and peer setup, scroll access, route, one-session consent, offline retry and stop")
        return
    check(len(sys.argv) == 3 and sys.argv[1] == "--case" and sys.argv[2] in CASES, "Invalid GTK case")
    case = sys.argv[2]
    voice, headset = CASES[case]
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import app
    from gi.repository import Gio

    global Gtk, GLib
    Gtk, GLib = app.Gtk, app.GLib
    blocked = Mock(side_effect=AssertionError("Unexpected external operation"))
    endpoint = Mock()
    endpoint.return_value.events.return_value = ()
    with ExitStack() as stack:
        for module, name in ((socket, "socket"), (app.subprocess, "Popen"), (app.chat, "identity_dir"),
                             (app.chat, "qr_png")):
            stack.enter_context(patch.object(module, name, blocked))
        stack.enter_context(patch.object(app.chat, "local_addresses", return_value=[]))
        stack.enter_context(patch.object(app.chat, "Endpoint", endpoint))
        stack.enter_context(patch.object(app, "preview_pair", None))
        stack.enter_context(patch.object(app.os, "access", return_value=False))
        options = SimpleNamespace(helper=HELPER, voice=voice, loopback=False, headset_card=None)
        model = app.MobileChat(options, audio_factory=blocked if voice else None,
                               audio_name="USB headset · card 3" if headset else "Silent preview",
                               relay_headset=headset)
        model.set_application_id("org.manjaro.MobileChat.RelayTest." + case)
        model.set_flags(Gio.ApplicationFlags.NON_UNIQUE)
        check(model.register(None) and not model.get_is_remote(), "Local GTK registration")
        model.activate()
        window = model.window
        try:
            window.unmaximize()
            window.resize(288 if headset else 320, 504)
            settle()
            check(window.get_allocated_width() <= 360 and window.get_allocated_height() <= 720,
                  "Window exceeds phone display")
            check(model.relay_option is None and model.peer_option is None and not model.relay_setup,
                  "Local must be the default")
            if headset:
                exercise(model, endpoint)
            else:
                click(window, "Internet relay")
                check(model.relay_option is None and not any(
                    isinstance(w, Gtk.Label) and w.get_text() == TITLE for w in widgets(window)
                ), "Unexpected checkbox for text or synthetic audio")
                endpoint.assert_not_called()
            if voice and not headset:
                check(model.peer_option is None, "Synthetic audio unexpectedly offered direct sharing")
            else:
                exercise_peer(model, endpoint, headset)
            blocked.assert_not_called()
        finally:
            window.destroy()
    print("PASS GTK", case)


if __name__ == "__main__":
    main()
