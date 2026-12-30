# SPDX-License-Identifier: GPL-2.0-only
"""Desktop preferences and read-only session details for the compact RAM image."""

from pathlib import Path
import re
import time


INTERFACE = "org.gnome.desktop.interface"
OPTIONS = {
    "clock-format": ("24-hour clock", "12h", "24h"),
    "clock-show-seconds": ("Show seconds", False, True),
    "show-battery-percentage": ("Battery percentage", False, True),
    "enable-animations": ("Animations", False, True),
}
UNAVAILABLE = "Unavailable"


class Preferences:
    """Only expose known keys whose installed schema accepts both switch states."""

    def __init__(self, gio, variant):
        self.targets = {}
        self.store = None
        try:
            source = gio.SettingsSchemaSource.get_default()
            schema = source.lookup(INTERFACE, True) if source else None
            if not schema or schema.get_path() != "/org/gnome/desktop/interface/":
                return
            self.store = gio.Settings.new_full(schema, None, None)
        except Exception:
            # A missing desktop backend must leave the session details usable.
            return
        for key, (_, off, on) in OPTIONS.items():
            try:
                if not schema.has_key(key):
                    continue
                spec = schema.get_key(key)
                kind = "b" if isinstance(off, bool) else "s"
                if self.store.get_value(key).get_type_string() != kind:
                    continue
                values = (variant(kind, off), variant(kind, on))
                if all(spec.range_check(value) for value in values):
                    self.targets[key] = values
            except Exception:
                continue

    def state(self, key):
        if key in self.targets:
            try:
                value = self.store.get_value(key).unpack()
                _, off, on = OPTIONS[key]
                if type(value) is type(off) and value in (off, on):
                    return value == on, self.store.is_writable(key)
            except Exception:
                pass
        return None, False

    def change(self, key, enabled):
        current, writable = self.state(key)
        if not writable or type(enabled) is not bool:
            return False
        if enabled == current:
            return True
        try:
            accepted = self.store.set_value(key, self.targets[key][enabled])
            return accepted and self.state(key)[0] == enabled
        except Exception:
            return False


def preview(now, use_24h, seconds):
    hour = now.tm_hour if use_24h else now.tm_hour % 12 or 12
    clock = f"{hour:02d}:{now.tm_min:02d}"
    if seconds:
        clock += f":{now.tm_sec:02d}"
    if not use_24h:
        clock += " AM" if now.tm_hour < 12 else " PM"
    return clock


def _text(path):
    try:
        with path.open("r", encoding="ascii") as stream:
            data = stream.read(8193)
        return data.strip() if len(data) <= 8192 else ""
    except (OSError, UnicodeError):
        return ""


def uptime(text):
    match = re.fullmatch(r"([0-9]{1,10})(?:\.[0-9]+)?", text.partition(" ")[0])
    if not match:
        return UNAVAILABLE
    days, minutes = divmod(int(match[1]) // 60, 1440)
    hours, minutes = divmod(minutes, 60)
    if days:
        return f"{days}d {hours}h {minutes}m"
    if hours:
        return f"{hours}h {minutes}m"
    return f"{minutes}m" if minutes else "Under a minute"


def memory(text):
    fields = dict(re.findall(r"^(MemTotal|MemAvailable):[ \t]+([0-9]{1,10}) kB$", text, re.M))
    total = int(fields.get("MemTotal", 0))
    available = int(fields.get("MemAvailable", -1))
    if total <= 0 or not 0 <= available <= total:
        return UNAVAILABLE
    return f"{available / 2**20:.1f} of {total / 2**20:.1f} GiB"


def battery(directory):
    # A peripheral may report its own charge. Never guess between batteries.
    try:
        supplies = [
            entry
            for entry in directory.iterdir()
            if _text(entry / "type") == "Battery"
            and _text(entry / "scope") in ("", "System")
            and _text(entry / "present") in ("", "1")
        ]
    except OSError:
        return UNAVAILABLE
    if len(supplies) != 1:
        return UNAVAILABLE
    supply = supplies[0]
    capacity = _text(supply / "capacity")
    if not re.fullmatch(r"[0-9]{1,3}", capacity) or int(capacity) > 100:
        return UNAVAILABLE
    status = _text(supply / "status")
    level = f"{int(capacity)}%"
    if status in ("Charging", "Discharging", "Not charging", "Full"):
        return f"{level} · {status}"
    return level


def details(root):
    # Ignore build identifiers, host names, board names and serial numbers.
    release = _text(root / "proc/sys/kernel/osrelease")
    version = re.fullmatch(
        r"([0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}(?:-rc[0-9]{1,3})?)(?:[-+].*)?", release
    )
    return {
        "Battery": battery(root / "sys/class/power_supply"),
        "Uptime": uptime(_text(root / "proc/uptime")),
        "Available RAM": memory(_text(root / "proc/meminfo")),
        "Kernel": f"Linux {version[1]}" if version else UNAVAILABLE,
    }


def build(ui):
    from gi.repository import Gio, GLib, Gtk

    prefs = Preferences(Gio, GLib.Variant)
    page = ui.box()
    root = ui.scroll(page)
    page.add(ui.label("Clock & display", "title"))
    card = ui.style(ui.box(gap=0), "card")
    page.add(card)
    clock = ui.label("", "value", wrap=False)
    card.add(clock)
    switches = {}
    for key in prefs.targets:
        name = OPTIONS[key][0]
        row = ui.box(horizontal=True)
        row.set_size_request(-1, 44)
        label = ui.label(name)
        label.set_hexpand(True)
        switch = Gtk.Switch()
        switch.set_size_request(62, 36)
        switch.set_valign(Gtk.Align.CENTER)
        label.set_mnemonic_widget(switch)
        switch.get_accessible().set_name(name)
        row.add(label)
        row.add(switch)
        card.add(row)
        switches[key] = switch
    message = ui.label("", "small")
    page.add(message)
    page.add(ui.label("Manjaro ARM", "title"))
    info = ui.style(ui.box(), "card")
    page.add(info)
    fields = {}
    for name, value in details(Path("/")).items():
        row = ui.box(horizontal=True)
        row.add(ui.label(name, "small", wrap=False))
        field = ui.label(value)
        field.set_hexpand(True)
        field.set_xalign(1)
        row.add(field)
        info.add(row)
        fields[name] = field
    page.add(ui.label("RAM edition · Resets on reboot.", "small subtle"))

    updating = False

    def tick():
        use_24h = "clock-format" not in switches or switches["clock-format"].get_active()
        seconds = "clock-show-seconds" in switches and switches["clock-show-seconds"].get_active()
        clock.set_text(preview(time.localtime(), use_24h, seconds))
        return True

    def refresh(*_args):
        nonlocal updating
        updating = True
        writable = False
        try:
            for key, switch in switches.items():
                state, allowed = prefs.state(key)
                switch.set_sensitive(allowed)
                switch.set_active(bool(state))
                writable |= allowed
            message.set_text(
                "For apps that follow system settings."
                if writable
                else "Desktop preferences are unavailable."
            )
            tick()
        finally:
            updating = False

    def changed(switch, _property, key):
        if updating or switch.get_active() == prefs.state(key)[0]:
            return
        accepted = prefs.change(key, switch.get_active())
        refresh()
        if not accepted:
            message.set_text("Couldn’t apply this change.")

    def update_info():
        for name, value in details(Path("/")).items():
            fields[name].set_text(value)
        return True

    refresh()
    for key, switch in switches.items():
        switch.connect("notify::active", changed, key)
    handlers = []
    if switches:
        for signal in ("changed", "writable-changed"):
            handlers.append(prefs.store.connect(signal, refresh))
    timers = GLib.timeout_add_seconds(1, tick), GLib.timeout_add_seconds(15, update_info)

    def cleanup(_root):
        for timer in timers:
            GLib.source_remove(timer)
        for handler in handlers:
            prefs.store.disconnect(handler)

    root.connect("destroy", cleanup)
    return root
