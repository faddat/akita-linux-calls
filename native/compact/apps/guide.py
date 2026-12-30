# SPDX-License-Identifier: GPL-2.0-only
"""Offline, session-aware help for the compact Manjaro desktop."""

import os
from pathlib import Path
import runpy


APPS = runpy.run_path(str(Path(__file__).with_name("catalog.py")))["APP"]
MODE = "/etc/akita-compact-mode"
LIB = "/usr/local/lib/akita/compact"
PACK = LIB + "/desk/apps.spec"
SILENT = "/usr/local/lib/akita/mm-chat/voice_demo.py"


def pairing(preview, silent):
    """The invite exchange button exists only on the isolated preview pair."""
    if preview:
        launch = ("Open Call Preview on both phones." if silent
                  else "Open Mobile Chat on both phones and choose Local network.")
        start = (
            ("Start Iroh chat", f"{launch} Tap Start sharing on each."),
            ("Swap invites", "Tap Exchange preview invites on both within 30 seconds. "
             "This needs a paired preview."),
            ("Connect once", "When the fields fill in, tap Connect on just one phone."),
        )
    else:
        start = (
            ("Start Iroh chat", "Both phones need the same private network. Open Mobile Chat "
             "and choose Local network."),
            ("Start sharing", "Select each phone’s own address. Tap Start sharing on both "
             "and leave both apps open."),
            ("Send one invite", "Use Copy invite and share it privately. On the other phone, "
             "paste it into Friend’s invite and tap Connect."),
        )
    return start + (
        ("Check both IDs", "Match Your ID on each screen to Friend’s ID on the other. "
         "Tap Accept only if every character matches. Otherwise tap Decline."),
        ("Send a test", "Type a message and tap Send. Delivered means it reached the other app. "
         "Disconnect clears the chat."),
    )


def connections(mode, usb, wifi, silent):
    if mode == "virt":
        cable = "A paired preview uses a private virtual link. It has no physical USB connection."
        radio = "The preview pair can chat without Wi-Fi or internet. It does not test the phone’s radio."
    elif mode == "akita":
        cable = ("USB networking is experimental. The phone’s local address is 169.254.42.1. "
                 "The link supplies no internet." if usb else "This build has no USB networking.")
        radio = ("Pixel Wi-Fi is unverified. Use only a trusted WPA2 test network. "
                 "Tap Turn off Wi-Fi when done. Closing the panel leaves it on."
                 if wifi else "The optional Wi-Fi panel is absent. Pixel Wi-Fi remains unverified.")
    else:
        cable = "USB networking is optional. A cable alone does not provide internet."
        radio = "The Wi-Fi panel is optional. Pixel Wi-Fi remains unverified."
    rows = (("USB", cable), ("Wi-Fi", radio))
    if silent:
        rows += (("Silent test", "In a paired chat, tap Call. Tap Answer on the other phone within "
                  "25 seconds. Look for Test frames received on both. No sound plays."),)
    return rows + (
        ("Calls", "Live audio, cellular data and carrier calls are unverified. "
         "There’s no emergency service. Use a separate working phone."),
    )


def topics(mode, *, pack=False, usb=False, wifi=False, silent=False):
    preview = mode == "virt"
    silent = preview and silent
    app = {key: names[int(pack)] for key, names in APPS.items()}
    pages = {
        f"PIN & {app['settings']}": (
            ("Each boot", "Choose a fresh PIN of 8–12 digits. Never reuse a real PIN. "
             "Tap Continue, repeat it and tap Set temporary PIN."),
            ("Unlock", "Swipe up on the lock screen and enter this PIN. Cancelling setup or timing out "
             "leaves the session locked."),
            (app["settings"], "Try Show seconds if available. Scroll down to check Available RAM and Uptime."),
            ("Before you restart", "Use sample data only. Local files live in RAM. Restarting clears "
             "your PIN, files, contacts and chat identity."),
        ),
        f"{app['files']} & {app['notes']}": (
            ("Write a note", f"In {app['notes']}, tap New note. Give it the title Picnic, "
             "type a list and tap Save."),
            ("Find the file", f"In {app['files']}, open Documents, tap Picnic.txt and choose Open note."),
            ("Keep two versions", "Change the title and tap Save copy to keep both versions."),
        ),
        "Sketch & Gallery": (
            ("Sketch", "Drag a finger across the canvas to draw. Choose another color for a second stroke."),
            ("Save your picture", "Tap Save, keep the suggested name and tap Save PNG. Find it in Pictures."),
            ("Gallery", "Tap Next to browse PNG and JPEG files and Zoom for a closer look. "
             "Try Make a sketch to draw another picture."),
        ),
        f"{app['clock']} & {app['contacts']}": (
            (app["clock"], "The clock shows UTC. The system time may be inaccurate."),
            ("Time ten seconds", "Under Timer, tap +10s and then Start. Keep the app visible. "
             "The timer finishes silently."),
            (app["contacts"], "Tap Add contact, enter a sample name and tap Save. "
             "An Iroh peer ID is optional. Saving it does not connect you."),
        ),
        f"{app['calc']} & Terminal": (
            (app["calc"], "For a 15% tip on 20, tap 20 + 15 % = to see the total, 23. Tap AC to clear."),
            ("Terminal", "Type pwd and tap Send to see your current folder. Try ls to list the files there."),
            ("Trouble in Terminal?", "Tap Ctrl+C to interrupt a command. Use Stop and then Start for a fresh shell."),
        ),
        "Pair two phones": pairing(preview, silent),
        "USB, Wi-Fi & calls": connections(mode, usb, wifi, silent),
    }
    if pack:
        pages["Full app pack"] = (
            ("Optional apps", "A matching pack adds desktop apps for one session. The built-in tools work without it."),
            ("At startup", "Use an authorized Mac and its Start Here guide to load the pack before PIN setup. "
             "The Mac never needs your PIN."),
            ("If you missed it", "The receiver closes before login. Keep using the built-in apps now. "
             "A new boot clears your work."),
        )
    return pages


def current():
    """Detect installed features only. Never probe a network or inspect user files."""
    try:
        with open(MODE, "rb") as source:
            mode = {b"virt\n": "virt", b"akita\n": "akita"}.get(source.read(8))
    except OSError:
        mode = None
    return topics(mode, pack=os.path.isfile(PACK),
                  usb=mode == "akita" and os.path.isfile(LIB + "/ncm.py"),
                  wifi=mode == "akita" and os.path.isfile(LIB + "/wlan/client.py"),
                  silent=mode == "virt" and os.path.isfile(SILENT))


def build(ui):
    from gi.repository import Gtk

    pages = current()
    stack = Gtk.Stack()
    stack.set_homogeneous(False)
    stack.set_transition_type(Gtk.StackTransitionType.SLIDE_LEFT_RIGHT)
    stack.set_transition_duration(150)
    index = ui.box(gap=5)
    stack.add_named(ui.scroll(index), "topics")
    index.pack_start(ui.label("Restarting clears this session.", "subtle"), False, False, 3)

    def open_topic(number, name):
        key = str(number)
        if stack.get_child_by_name(key) is None:
            page = ui.box()
            bar = ui.box(horizontal=True)
            back = ui.button("‹  All topics", lambda: stack.set_visible_child_name("topics"), "primary")
            bar.pack_start(back, False, False, 0)
            bar.pack_end(ui.label(f"{number} / {len(pages)}", "small"), False, False, 4)
            page.pack_start(bar, False, False, 0)
            section = ui.box()
            section.pack_start(ui.label(name, "title"), False, False, 2)
            for heading, body in pages[name]:
                card = ui.style(ui.box(gap=3), "card")
                card.pack_start(ui.label(heading, "small subtle"), False, False, 0)
                card.pack_start(ui.label(body), False, False, 0)
                section.pack_start(card, False, False, 0)
            page.pack_start(ui.scroll(section), True, True, 0)
            stack.add_named(page, key)
            page.show_all()
        stack.set_visible_child_name(key)

    for number, name in enumerate(pages, 1):
        button = ui.button("", lambda i=number, title=name: open_topic(i, title))
        button.set_size_request(-1, 44)
        if button.get_child() is not None:
            button.get_child().destroy()
        row = ui.box(gap=9, horizontal=True)
        row.pack_start(ui.label(f"{number:02}", "small", wrap=False), False, False, 0)
        row.pack_start(ui.label(name), True, True, 0)
        row.pack_end(ui.label("›", "value", wrap=False), False, False, 0)
        button.add(row)
        button.get_accessible().set_name(name)
        index.pack_start(button, False, False, 0)
    return stack
