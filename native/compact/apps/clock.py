# SPDX-License-Identifier: GPL-2.0-only
"""UTC and two independent elapsed-time controls for the compact desktop."""

import time


SECOND = 1_000_000_000
TENTH = SECOND // 10
MAX_TIMER = (99 * 60 + 59) * SECOND


def utc(timestamp):
    try:
        stamp = time.gmtime(timestamp)
        return time.strftime("%H:%M:%S", stamp), time.strftime("%a, %d %b %Y", stamp)
    except (OSError, OverflowError, ValueError):
        return "--:--:--", "Date unavailable"


def stopwatch_text(elapsed):
    minutes, tenths = divmod(elapsed // TENTH, 600)
    hours, minutes = divmod(minutes, 60)
    prefix = f"{hours}:" if hours else ""
    return f"{prefix}{minutes:02}:{tenths // 10:02}.{tenths % 10}"


def timer_text(remaining):
    # A positive fraction of the last second still reads 00:01.
    minutes, seconds = divmod((remaining + SECOND - 1) // SECOND, 60)
    return f"{minutes:02}:{seconds:02}"


def next_tick_ms(wall_ns, stopwatch_ns=None, timer_ns=None):
    """Wake on the next visible digit change, with a 10 ms floor for close edges."""
    delay = SECOND - wall_ns % SECOND
    if stopwatch_ns is not None:
        delay = min(delay, TENTH - stopwatch_ns % TENTH)
    if timer_ns:
        delay = min(delay, (timer_ns - 1) % SECOND + 1)
    return max(10, (delay + 999_999) // 1_000_000)


class Counter:
    """Only monotonic nanoseconds enter this model. Ticks never accumulate."""

    def __init__(self, countdown=False):
        self.limit = 0 if countdown else None
        self.started = None
        self.saved = 0

    @property
    def ready(self):
        return self.started is None and self.saved == 0

    @property
    def finished(self):
        return not self.ready and self.saved == self.limit

    @property
    def action(self):
        if self.started is not None:
            return "Pause"
        if self.finished:
            return "Again"
        return "Start" if self.ready else "Resume"

    def can_add(self, seconds):
        return (
            self.limit is not None
            and self.ready
            and seconds > 0
            and self.limit + seconds * SECOND <= MAX_TIMER
        )

    def add(self, seconds):
        if self.can_add(seconds):
            self.limit += seconds * SECOND

    def elapsed(self, now):
        if self.started is None:
            return self.saved
        value = self.saved + (now - self.started)
        if self.limit is not None and value >= self.limit:
            self.saved = self.limit
            self.started = None
            return self.saved
        return value

    def toggle(self, now):
        if self.started is not None:
            # A late Pause must finish the timer without starting it again.
            self.saved = self.elapsed(now)
            self.started = None
        elif self.limit != 0:
            if self.finished:
                self.saved = 0
            self.started = now

    def reset(self):
        # Reset restores the chosen duration. Clear edits it back to zero.
        if self.ready and self.limit is not None:
            self.limit = 0
        self.started = None
        self.saved = 0


def build(ui):
    from gi.repository import GLib, Gtk

    page = ui.box()
    root = ui.scroll(page)
    watch, timer = Counter(), Counter(countdown=True)
    source = 0

    def card(title, size):
        section = ui.style(ui.box(gap=6), "card")
        section.set_border_width(8)
        page.pack_start(section, False, False, 0)
        row = ui.box(gap=4, horizontal=True)
        row.pack_start(ui.label(title, "title", wrap=False), False, False, 0)
        value = ui.style(ui.label("", size, wrap=False), "mono")
        value.set_xalign(1)
        row.pack_end(value, True, True, 0)
        section.add(row)
        return section, value

    def button(row, label, action, style=""):
        def press():
            action()
            refresh()

        item = ui.button(label, press, style)
        row.pack_start(item, True, True, 0)
        return item

    def controls(section, counter):
        row = ui.box(gap=6, horizontal=True)
        row.set_homogeneous(True)
        section.add(row)
        toggle = button(
            row, "Start", lambda: counter.toggle(time.monotonic_ns()), "primary"
        )
        reset = button(row, "Reset", counter.reset)
        return toggle, reset

    clock, wall = card("UTC", "value")
    date = ui.label("")
    clock.add(date)
    clock.add(ui.label("System time may be unset or inaccurate.", "small"))

    stopwatch, elapsed = card("Stopwatch", "numeric")
    run, reset = controls(stopwatch, watch)

    countdown, left = card("Timer", "value")
    progress = Gtk.ProgressBar()
    countdown.add(progress)
    row = ui.box(gap=4, horizontal=True)
    row.set_homogeneous(True)
    countdown.add(row)
    steps = {}
    for label, seconds in (("+1s", 1), ("+10s", 10), ("+1m", 60), ("+5m", 300)):
        steps[seconds] = button(row, label, lambda n=seconds: timer.add(n))
    start, clear = controls(countdown, timer)
    countdown.add(ui.label("Keep Clock visible. The timer finishes silently.", "small"))

    def cancel(*_):
        nonlocal source
        if source:
            GLib.source_remove(source)
            source = 0

    def tick():
        nonlocal source
        source = 0
        refresh()
        return False

    def refresh(*_):
        nonlocal source
        cancel()
        clock_ns, now = time.time_ns(), time.monotonic_ns()
        current, today = utc(clock_ns // SECOND)
        measured = watch.elapsed(now)
        used = timer.elapsed(now)
        remaining = timer.limit - used
        for widget, text in (
            (wall, current),
            (date, today),
            (elapsed, stopwatch_text(measured)),
            (left, "Time’s up" if timer.finished else timer_text(remaining)),
        ):
            if widget.get_text() != text:
                widget.set_text(text)
        for widget, text in (
            (run, watch.action),
            (start, timer.action),
            (clear, "Clear" if timer.ready else "Reset"),
        ):
            if widget.get_label() != text:
                widget.set_label(text)
        progress.set_fraction(used / timer.limit if timer.limit else 0)
        reset.set_sensitive(not watch.ready)
        start.set_sensitive(timer.limit > 0)
        clear.set_sensitive(timer.limit > 0)
        for seconds, item in steps.items():
            item.set_sensitive(timer.can_add(seconds))

        if root.get_mapped():
            delay = next_tick_ms(
                clock_ns,
                measured if watch.started is not None else None,
                remaining if timer.started is not None else None,
            )
            source = GLib.timeout_add(delay, tick)

    root.connect("map", refresh)
    root.connect("unmap", cancel)
    root.connect("destroy", cancel)
    refresh()
    return root
