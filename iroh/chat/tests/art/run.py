#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Exercise the APK's Bridge on Android ART against a native Linux release."""
import base64
from contextlib import ExitStack
import json
import os
from pathlib import Path
import re
import resource
import select
import signal
import socket
import stat
import subprocess
import sys
import time
import zipfile


WORK = "/data/local/tmp/mm"
ART = "/apex/com.android.art"
BOOT = ":".join([
    *(f"{ART}/javalib/{jar}.jar" for jar in
      ("core-oj", "core-libart", "okhttp", "bouncycastle", "apache-xml")),
    "/apex/com.android.i18n/javalib/core-icu4j.jar",
    "/apex/com.android.conscrypt/javalib/conscrypt.jar",
])
ENV = dict(PATH="/system/bin", LANG="C", HOME=WORK, TMPDIR=WORK + "/tmp",
           ANDROID_ROOT="/system", ANDROID_DATA="/data", ANDROID_EXPAND="/mnt/expand",
           ANDROID_ART_ROOT=ART, ANDROID_I18N_ROOT="/apex/com.android.i18n",
           ANDROID_TZDATA_ROOT="/apex/com.android.tzdata",
           ANDROID_CONSCRYPT_ROOT="/apex/com.android.conscrypt",
           BOOTCLASSPATH=BOOT, DEX2OATBOOTCLASSPATH=BOOT)
DEX = [ART + "/bin/dalvikvm64", "-Xint", "-Xmx192m", "-Xbootclasspath:" + BOOT,
       "-Djava.io.tmpdir=" + ENV["TMPDIR"], "-Duser.home=" + WORK,
       "-Djava.library.path=" + WORK + "/lib", "-cp",
       WORK + "/art-peer.jar:" + WORK + "/app.apk", "org.manjaro.mobile.chat.JavaPeer"]


class Failure(Exception):
    """Only static diagnostic labels, never input, paths or peer data."""


def check(ok, label):
    if not ok:
        raise Failure(label)


def deadline(*_):
    raise Failure("deadline")


def key_check(fd, cleanup=False):
    if cleanup and not os.listdir(fd):
        return
    check(os.listdir(fd) == ["identity"], "unexpected files")
    meta = os.stat("identity", dir_fd=fd, follow_symlinks=False)
    check(stat.S_ISREG(meta.st_mode) and meta.st_uid == 1000 and meta.st_nlink == 1 and
          stat.S_IMODE(meta.st_mode) == 0o600 and meta.st_size == 32, "private key metadata")
    if cleanup:
        os.unlink("identity", dir_fd=fd)


def prepare(stack, app, directory):
    path = app / directory
    check(path.resolve(strict=True) == path, "directory path")
    fd = os.open(path, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY)
    stack.callback(os.close, fd)
    meta = os.fstat(fd)
    check(stat.S_IMODE(meta.st_mode) == 0o700 and meta.st_uid == 1000 and
          not os.listdir(fd), "fresh identity directory")
    stack.callback(key_check, fd, True)
    return fd


def check_artifacts(app):
    for name in ("app.apk", "art-peer.jar", "lib/libmobile_chat.so", "mm-chat"):
        path = app / name
        meta = path.lstat()
        check(path.resolve(strict=True) == path and stat.S_ISREG(meta.st_mode)
              and meta.st_uid == 1000 and 0 < meta.st_size <= 64 * 1024 ** 2
              and stat.S_IMODE(meta.st_mode) == (0o700 if name == "mm-chat" else 0o400),
              "staged test artifact")
    with zipfile.ZipFile(app / "app.apk") as apk:
        lib = "lib/arm64-v8a/libmobile_chat.so"
        check(apk.getinfo(lib).file_size < 64 * 1024 ** 2 and
              apk.read(lib) == (app / "lib/libmobile_chat.so").read_bytes(), "APK native payload")
    with zipfile.ZipFile(app / "art-peer.jar") as jar:
        check(jar.namelist() == ["classes.dex"] and jar.getinfo("classes.dex").file_size < 32768,
              "test jar")
        dex = jar.read("classes.dex")
        check(int.from_bytes(dex[96:100], "little") == 1 and
              b"Lorg/manjaro/mobile/chat/JavaPeer;\x00" in dex, "test class")


class Peer:
    def __init__(self, stack, prefix, android, *, voice=False):
        self.command_pipe = android
        self.label = "ART" if android else "Linux"
        command = DEX if android else [WORK + "/mm-chat", "--stdio"]
        self.process = subprocess.Popen(
            [*prefix, *command], env=ENV, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, bufsize=0)
        stack.callback(self.close)
        directory = "/art-test" if android else "/cli-test"
        self.send("start", dir=WORK + directory, bind="127.0.0.1", port=0, **({"voice": True} if voice else {}))
        self.accept_ready(self.expect("ready"))

    def accept_ready(self, ready):
        self.id, self.invite = ready["id"], ready["invite"]
        check(re.fullmatch("[0-9a-f]{64}", self.id) and
              re.fullmatch(r"mm1\.[A-Za-z0-9_-]{72}", self.invite), "LAN invite")
        raw = base64.urlsafe_b64decode(self.invite[4:])
        self.port = int.from_bytes(raw[36:38], "big")
        check(raw[:32].hex() == self.id and raw[32:36] == b"\x7f\0\0\1" and self.port
              and ready["addr"] == f"127.0.0.1:{self.port}" and "relay" not in ready,
              "loopback destination")

    def close(self):
        if self.process.poll() is None:
            self.process.kill()
        self.process.wait(timeout=3)
        self.process.stdin.close()
        self.process.stdout.close()

    def write(self, data):
        data += b"\n"
        while data:
            size = self.process.stdin.write(data)
            check(size, "pipe closed")
            data = data[size:]

    def read(self):
        stream = self.process.stdout
        check(select.select([stream], [], [], 20)[0], "pipe deadline")
        data = stream.readline(32769)
        check(data.endswith(b"\n"), self.label + " pipe")
        return data[:-1]

    def send(self, kind, **fields):
        raw = json.dumps(dict(type=kind, **fields), ensure_ascii=False).encode()
        if self.command_pipe:
            raw = (b"start " if kind == "start" else b"command ") + raw
        self.write(raw)
        if self.command_pipe:
            check(self.read() == b"ok", self.label + " command")

    def poll(self):
        if self.command_pipe:
            self.write(b"poll")
            line = self.read()
            if line == b"empty":
                return None
        elif not select.select([self.process.stdout], [], [], 0)[0]:
            return None
        else:
            line = self.read()
        event = json.loads(line.decode("utf-8"))
        check(type(event) is dict, self.label + " event")
        return event

    def event(self):
        until = time.monotonic() + 15
        while (event := self.poll()) is None:
            check(time.monotonic() < until, self.label + " poll deadline")
            time.sleep(.01)
        return event

    def expect(self, kind, **fields):
        event = self.event()
        check(event["type"] == kind, self.label + " " + kind)
        for name, value in fields.items():
            check(type(event[name]) is type(value) and event[name] == value, "event mismatch")
        return event

    def stop(self):
        if self.command_pipe:
            self.write(b"stop")
            check(self.read() == b"ok", self.label + " stop")
        else:
            self.send("stop")
            self.expect("stopped")
        check(self.process.wait(timeout=8) == 0 and not self.process.stdout.read(1),
              "clean shutdown")


def session(caller, listener, tag):
    caller.send("connect", invite=listener.invite)
    caller.expect("connecting", peer=listener.id)
    listener.expect("incoming", peer=caller.id)
    listener.send("accept", peer=caller.id)
    listener.expect("connected", peer=caller.id)
    caller.expect("connected", peer=listener.id)
    for sender, receiver, message in (
            (caller, listener, "សួស្តី 🌿\n\t\"ឆ្លើយតប\" e\u0301"),
            (listener, caller, "🌏" * 1024)):
        sender.send("send", tag=tag, text=message)
        receiver.expect("message", peer=sender.id, text=message, tag=tag)
        sender.expect("delivered", tag=tag)
    listener.send("disconnect")
    listener.expect("disconnected", reason="ended")
    caller.expect("disconnected", reason="ended")


def check_sandbox(prefix):
    check(len(prefix) >= 2 and Path(prefix[0]).is_absolute(), "sandbox launcher")
    root = Path(prefix[-1])
    check(root.is_absolute() and root != Path("/") and root.resolve(strict=True) == root,
          "disposable sandbox root")
    check(sys.platform == "linux" and os.uname().machine == "aarch64" and
          [name for _, name in socket.if_nameindex()] == ["lo"], "isolated ARM64 loopback")
    app = root / WORK[1:]
    check_artifacts(app)
    return app


def run(prefix):
    app = check_sandbox(prefix)
    with ExitStack() as stack:
        a = prepare(stack, app, "art-test")
        b = prepare(stack, app, "cli-test")
        linux = Peer(stack, prefix, False)
        android = Peer(stack, prefix, True)
        key_check(a)
        key_check(b)
        check(android.id != linux.id and android.port != linux.port, "independent peers")
        session(android, linux, 1)
        session(linux, android, 2)
        android.stop()
        linux.stop()


if __name__ == "__main__":
    os.umask(0o077)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    signal.signal(signal.SIGALRM, deadline)
    signal.signal(signal.SIGTERM, deadline)
    signal.alarm(75)
    try:
        run(sys.argv[1:])
    except Failure as error:
        sys.exit("FAIL ART loopback: " + str(error))
    except (Exception, KeyboardInterrupt) as error:
        sys.exit("FAIL ART loopback: " + type(error).__name__)
    finally:
        signal.alarm(0)
    print("PASS APK Bridge on ART ↔ Linux, 2 loopback sessions, 4 UTF-8 deliveries, clean stop")
