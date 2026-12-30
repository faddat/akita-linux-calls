#!/usr/bin/python3
# SPDX-License-Identifier: GPL-2.0-only
"""Exercise real GTK call controls on two private Xvfb displays. Synthetic PCM only."""

from contextlib import ExitStack
import os
from pathlib import Path
import re
import resource
import select
import signal
import stat
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
TEXT = "សួស្តី 🌿\nAudio check"


def check(value):
    if not value:
        raise ValueError("fixture")


def peer(helper):
    # This entry point is only used by launch() below. Avoid the user's
    # display, D-Bus session, personal files and real audio adapters.
    check(all(stat.S_ISFIFO(os.fstat(fd).st_mode) for fd in (0, 1)))
    check(Path.home() == Path.cwd() == Path(os.environ["XDG_STATE_HOME"]))
    check(bool(re.fullmatch(r":\d+", os.environ["DISPLAY"])))
    sys.path[:0] = [str(HERE.parent), str(HERE)]
    from synthetic_app import Synthetic
    from voice_lab import supported
    import app

    check(supported(helper))
    options = SimpleNamespace(voice=True, loopback=True, helper=helper, headset_card=None)
    counts = dict(tx=0, rx=0, opened=0, closed=0, error=0)

    class Audio(Synthetic):
        def __init__(self):
            super().__init__(self.report_status)

        def report_status(self, name):
            if name == "START":
                counts["opened"] += 1
            elif name == "STOP":
                counts["closed"] += 1
            elif name == "RX INVALID":
                counts["error"] += 1

        def capture(self):
            frame = super().capture()
            counts["tx"] += frame is not None
            return frame

        def receive(self, frame):
            super().receive(frame)
            check(self.remote == "LINUX")
            counts["rx"] += 1

    model = app.MobileChat(options, audio_factory=Audio, audio_name="Synthetic audio")
    context = app.GLib.MainContext.default()

    def wait(condition):
        end = time.monotonic() + 12
        while not condition():
            check(not counts["error"] and time.monotonic() < end)
            for _ in range(32):
                if not context.iteration(False):
                    break
            time.sleep(.003)

    def find(view, title):
        if isinstance(view, app.Gtk.Button) and view.get_label() == title:
            return view if view.get_mapped() and view.get_sensitive() else None
        if isinstance(view, app.Gtk.Container):
            for child in view.get_children():
                button = find(child, title)
                if button:
                    return button
        return None

    def press(title):
        wait(lambda: find(model.window, title))
        find(model.window, title).clicked()

    def focus():
        win = model.window.get_window()
        win.get_display().sync()
        subprocess.run(["xdotool", "windowfocus", str(win.get_xid())], check=True, timeout=3)
        wait(model.foreground)

    check(model.register(None) and not model.get_is_remote())
    model.activate()
    wait(lambda: model.window and model.window.get_mapped())
    focus()
    press("Start sharing")
    wait(lambda: model.page == "ready")
    check(model.chat.addr.startswith("127.0.0.1:"))
    print(model.chat.invite, flush=True)
    while True:
        wait(lambda: select.select([sys.stdin], [], [], 0)[0])
        command = sys.stdin.readline(120).strip()
        check(command)
        result = "ok"
        if command.startswith("mm1."):
            model.entry.set_text(command)
            press("Connect")
        elif command == "ready":
            wait(lambda: model.voice and model.voice.state == "ready")
            check(counts["opened"] == counts["closed"])
        elif command == "active":
            wait(lambda: model.voice.state == "active")
            check(counts["opened"] == counts["closed"] + 1)
        elif command == "send":
            check(not model.send_button.get_focus_on_click() and model.send_button.get_can_focus())
            model.editor.get_buffer().set_text(TEXT)
            press("Send")
            wait(lambda: model.chat.messages and model.chat.messages[-1].delivered)
        elif command == "read":
            wait(lambda: model.chat.messages and not model.chat.messages[-1].outgoing)
            check(model.chat.messages[-1].text == TEXT)
        elif command == "counts":
            result = " ".join(map(str, counts.values()))
        elif command == "hide":
            model.window.hide()
            wait(lambda: not model.foreground())
            check(counts["opened"] == counts["closed"])
        elif command == "stop":
            model.stop()
            model.window.destroy()
            check(model.chat is None and not counts["error"])
            return
        else:
            press(command)
            if command in ("Mute", "Unmute"):
                wait(lambda: model.voice.pending_mute is None)
                check(model.voice.muted == (command == "Mute"))
        print(result, flush=True)


def launch(stack, helper):
    root = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="gtk-voice-"))).resolve()
    env = {name: str(root) for name in ("HOME", "TMPDIR", "XDG_STATE_HOME", "XDG_CACHE_HOME",
                                         "XDG_RUNTIME_DIR", "XDG_CONFIG_HOME", "XDG_DATA_HOME")}
    env.update(PATH="/usr/bin:/bin", LC_ALL="C.UTF-8", GDK_BACKEND="x11", NO_AT_BRIDGE="1",
               GSETTINGS_BACKEND="memory")
    proc = subprocess.Popen(
        ["xvfb-run", "-a", "-s", "-screen 0 360x720x24 -nolisten tcp", "dbus-run-session", "--",
         sys.executable, "-IB", str(Path(__file__).resolve()), "--peer", helper],
        cwd=root, env=env, start_new_session=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL, bufsize=0)

    def close():
        if proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGTERM)
                proc.wait(timeout=4)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait(timeout=3)
            except ProcessLookupError:
                pass
        proc.stdin.close()
        proc.stdout.close()

    stack.callback(close)
    invite = proc.stdout.readline(128).strip()
    check(re.fullmatch(rb"mm1\.[A-Za-z0-9_-]{72}", invite))
    return proc, invite.decode("ascii")


def command(proc, name):
    proc.stdin.write(name.encode("ascii") + b"\n")
    if name == "stop":
        check(proc.wait(timeout=5) == 0)
        return
    answer = proc.stdout.readline(128).strip()
    if name == "counts":
        tx, rx, opened, closed, errors = map(int, answer.split())
        check(not errors)
        return tx, rx, opened, closed
    check(answer == b"ok")


def exercise(caller, listener, number):
    command(caller, "Call")
    command(listener, "Decline")
    for proc in (caller, listener):
        command(proc, "ready")
        check(command(proc, "counts")[2:] == (number - 1, number - 1))
    command(caller, "Call")
    command(listener, "Answer")
    for proc in (caller, listener):
        command(proc, "active")
    initial = [command(proc, "counts")[1] for proc in (caller, listener)]
    command(caller, "send")
    command(listener, "read")
    time.sleep(.8)
    for proc, start in zip((caller, listener), initial):
        check(command(proc, "counts")[1] >= start + 12)
    command(caller, "Mute")
    time.sleep(.4)
    a = command(caller, "counts")
    b = command(listener, "counts")
    time.sleep(.6)
    c = command(caller, "counts")
    d = command(listener, "counts")
    check(a[0] == c[0] and b[1] == d[1] and c[1] >= a[1]+5 and d[0] >= b[0]+5)
    command(caller, "Unmute")
    time.sleep(.65)
    check(command(listener, "counts")[1] >= d[1] + 8)
    command(listener, "End call" if number == 1 else "hide")
    for proc in (caller, listener):
        command(proc, "ready")
        check(command(proc, "counts")[2:] == (number, number))


def main():
    check(sys.platform == "linux" and os.getuid() != 0)
    if len(sys.argv) == 3 and sys.argv[1] == "--peer":
        peer(sys.argv[2])
        return
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python3 -IB windows.py /path/to/voice-enabled/mm-chat")
    helper = str(Path(sys.argv[1]).resolve(strict=True))
    def timeout(*_):
        raise TimeoutError()
    signal.signal(signal.SIGALRM, timeout)
    signal.alarm(75)
    with ExitStack() as stack:
        a, _ = launch(stack, helper)
        b, invite = launch(stack, helper)
        command(a, invite)
        command(b, "Accept")
        for proc in (a, b):
            command(proc, "ready")
        exercise(a, b, 1)
        exercise(b, a, 2)
        for proc in (a, b):
            command(proc, "stop")
    print("PASS two GTK windows, two calls, synthetic audio, mute, chat and focus loss.")


if __name__ == "__main__":
    os.umask(0o077)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    try:
        main()
    except Exception:
        raise SystemExit("GTK call check failed.") from None
