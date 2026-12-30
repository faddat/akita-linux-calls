# SPDX-License-Identifier: GPL-2.0-only
"""A line-at-a-time local Bash session for the compact RAM desktop."""
import codecs
import errno
import os
import signal
import subprocess
import termios
import threading


HOME = "/home/handset"
ACCOUNT = (1000, 1000, 1000, 1000)
# Give Bash its own controlling terminal without forking Python code in GTK.
PREFIX = ("/usr/bin/setpriv", "--no-new-privs", "--", "/usr/bin/setsid", "--ctty", "--")
BASH = "/usr/bin/bash"
MAX_LINE = 2048
MAX_CHARS = 16000
MAX_LINES = 300


def line(text):
    data = text.encode("utf-8")
    if len(data) > MAX_LINE:
        raise ValueError("Line too long · 2 KB maximum")
    if any(c < " " or "\x7f" <= c <= "\x9f" or c in "\u2028\u2029" for c in text):
        raise ValueError("Enter one line without control characters")
    return data + b"\n"


class Transcript:
    """Decode split UTF-8 and discard terminal controls, including split CSI/OSC."""
    def __init__(self):
        self.decoder = codecs.getincrementaldecoder("utf-8")("replace")
        self.escape = ""
        self.cr = False
        self.text = ""

    def feed(self, data, final=False):
        chars = []
        for c in self.decoder.decode(data, final):
            after_cr, self.cr = self.cr, c == "\r"
            if c in "\r\n\u2028\u2029":
                self.escape = ""
                if not (after_cr and c == "\n"):
                    chars.append("\n")
            elif self.escape == "string":
                if c in "\a\x9c":
                    self.escape = ""
                elif c == "\x1b":
                    self.escape = "end"
            elif self.escape == "end":
                self.escape = "" if c == "\\" else "string"
            elif c == "\x1b":
                self.escape = "esc"
            elif self.escape == "esc":
                self.escape = "csi" if c == "[" else "string" if c in "]PX^_" else ""
            elif self.escape == "csi":
                if "@" <= c <= "~":
                    self.escape = ""
            elif c == "\t" or (c >= " " and not "\x7f" <= c <= "\x9f"):
                chars.append(c)

        # Apply just the changed prefix/suffix to GTK to preserve scrollback.
        old = len(self.text)
        added = "".join(chars)
        tail = (self.text + added)[-MAX_CHARS:]
        self.text = "\n".join(tail.rsplit("\n", MAX_LINES)[-MAX_LINES:])
        drop = old + len(added) - len(self.text)
        return min(old, drop), added[max(0, drop - old):]


def reap(proc):
    try:
        proc.wait(timeout=0.4)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()


class Shell:
    def __init__(self):
        if (os.getuid(), os.geteuid(), os.getgid(), os.getegid()) != ACCOUNT:
            raise PermissionError("Handset session required")
        env = dict(HOME=HOME, USER="handset", LOGNAME="handset", SHELL=BASH,
                   PATH="/usr/bin:/bin", LC_ALL="C.UTF-8", TERM="dumb", PAGER="cat",
                   PS1=r"\w $ ", PS2="> ", HISTFILE="/dev/null", HISTSIZE="0")
        self.pending = b""
        # A background writer may outlive Bash and keep the PTY readable.
        self.drain = MAX_CHARS
        self.fd, slave = os.openpty()
        try:
            os.set_blocking(self.fd, False)
            termios.tcsetwinsize(slave, (18, 30))
            self.proc = subprocess.Popen(
                [*PREFIX, BASH, "--noprofile", "--norc", "--noediting", "-i"],
                cwd=HOME, env=env, umask=0o077, close_fds=True,
                stdin=slave, stdout=slave, stderr=slave)
        except BaseException:
            os.close(self.fd)
            raise
        finally:
            os.close(slave)

    def queue(self, data):
        if self.pending and data != b"\x03":
            raise ValueError("Input busy · try Ctrl+C")
        self.pending = data

    def poll(self):
        """One bounded, nonblocking burst per tick. None means end of session."""
        exited = self.proc.poll() is not None
        if exited and self.drain <= 0:
            return None
        if not exited and self.pending:
            try:
                written = os.write(self.fd, self.pending)
                self.pending = self.pending[written:]
            except BlockingIOError:
                pass
        try:
            data = os.read(self.fd, 4096)
            if exited:
                self.drain -= len(data)
            return data or None
        except BlockingIOError:
            return None if exited else b""
        except OSError as exc:
            if exc.errno != errno.EIO:  # Linux PTY hangup
                raise
            return None

    def close(self):
        if self.fd is None:
            return
        fd, self.fd = self.fd, None
        self.pending = b""
        try:
            if self.proc.poll() is None:
                # Only the foreground job in this shell's private session.
                try:
                    job = os.tcgetpgrp(fd)
                    if job > 1 and job != self.proc.pid and os.getsid(job) == self.proc.pid:
                        os.killpg(job, signal.SIGKILL)
                except OSError:
                    pass
                self.proc.send_signal(signal.SIGHUP)
        finally:
            os.close(fd)
        if self.proc.poll() is None:
            threading.Thread(target=reap, args=(self.proc,)).start()


def build(ui):
    from gi.repository import GLib, Gtk

    root = ui.box(gap=5)
    hint = ui.label("", "small")
    root.pack_start(hint, False, False, 0)
    view = ui.style(Gtk.TextView(), "mono")
    view.get_accessible().set_name("Terminal output")
    view.set_editable(False)
    view.set_cursor_visible(False)
    view.set_wrap_mode(Gtk.WrapMode.CHAR)
    view.set_left_margin(5)
    view.set_right_margin(5)
    buf = view.get_buffer()
    end = buf.create_mark(None, buf.get_end_iter(), False)
    scroll = ui.scroll(view)
    scroll.set_min_content_height(48)
    root.pack_start(scroll, True, True, 0)
    entry = ui.entry("Command or input")
    entry.set_width_chars(6)
    entry.set_property("truncate-multiline", False)
    hints = Gtk.InputHints.NO_SPELLCHECK
    if hasattr(Gtk.InputHints, "PRIVATE"):
        hints |= Gtk.InputHints.PRIVATE
    entry.set_input_hints(hints)

    shell = None
    transcript = Transcript()
    timer = None
    follow = True
    guide = "Line mode · input is visible\nNo full-screen apps"

    def append(data, final=False):
        nonlocal follow
        drop, text = transcript.feed(data, final)
        adj = scroll.get_vadjustment()
        pinned = adj.get_value() + adj.get_page_size() >= adj.get_upper() - 4
        if drop:
            buf.delete(buf.get_start_iter(), buf.get_iter_at_offset(drop))
        if text:
            buf.insert(buf.get_end_iter(), text)
            if follow or pinned:
                view.scroll_to_mark(end, 0, True, 0, 1)
                follow = False

    def clear():
        transcript.text = ""
        buf.set_text("")

    def controls(active):
        for widget in (entry, send, interrupt, eof):
            widget.set_sensitive(active)
        toggle.set_label("Stop" if active else "Start")
        toggle.get_style_context().remove_class("primary" if active else "danger")
        ui.style(toggle, "danger" if active else "primary")

    def stop(message="Shell stopped"):
        nonlocal shell, timer
        if timer is not None:
            GLib.source_remove(timer)
            timer = None
        if shell is not None:
            shell.close()
            shell = None
            append(b"", final=True)
        entry.set_text("")
        controls(False)
        hint.set_text(message)

    def tick():
        nonlocal timer
        try:
            data = shell.poll()
        except OSError:
            timer = None
            stop("Terminal unavailable · try Start")
            return False
        if data is None:
            timer = None
            status = shell.proc.poll()
            stop("Shell exited" if status is None else f"Shell exited · status {status}")
            return False
        if data:
            append(data)
        return True

    def start():
        nonlocal shell, timer, transcript, follow
        try:
            shell = Shell()
        except OSError:
            stop("Could not start Bash")
            return
        clear()
        transcript = Transcript()
        follow = True
        hint.set_text(guide)
        controls(True)
        timer = GLib.timeout_add(40, tick)

    def submit(control=None):
        nonlocal follow
        if shell is None:
            return
        try:
            shell.queue(control if control else line(entry.get_text()))
        except ValueError as exc:
            hint.set_text(str(exc))
            return
        if not control:
            entry.set_text("")
        hint.set_text(guide)
        follow = True

    row = ui.box(gap=4, horizontal=True)
    entry.connect("activate", lambda *_: submit())
    send = ui.button("Send", submit, "primary")
    row.pack_start(entry, True, True, 0)
    row.pack_start(send, False, False, 0)
    root.pack_start(row, False, False, 0)
    bar = ui.box(gap=3, horizontal=True)
    interrupt = ui.button("Ctrl+C", lambda: submit(b"\x03"))
    eof = ui.button("EOF", lambda: submit(b"\x04"))
    toggle = ui.button("Start", lambda: stop() if shell else start())
    for button in (interrupt, eof, ui.button("Clear", clear), toggle):
        button.set_focus_on_click(False)
        bar.pack_start(button, True, True, 0)
    send.set_focus_on_click(False)
    root.pack_start(bar, False, False, 0)
    ui.on_close(stop)
    root.connect("destroy", lambda *_: stop() if shell else None)
    start()
    return root
