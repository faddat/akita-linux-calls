#!/usr/bin/python3
# SPDX-License-Identifier: GPL-2.0-only
"""Unprivileged launcher and private session pairing for an Akita RAM seat."""

import fcntl
import json
import os
from pathlib import Path
import resource
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "iroh")]
from pair import APP, BINARY, PHONE, address, command, identity, keygen, parse_pairs, private, require  # noqa: E402


def route_ok(entries, route, v4, v6, target):
    require(not v4 and not v6 and len(entries) == len(route) == 1)
    entry, path = entries[0], route[0]
    require(entry["ifname"] == "usb0" and {"UP", "LOWER_UP"} <= set(entry["flags"]))
    require([(a["family"], a["local"], a["prefixlen"]) for a in entry["addr_info"]]
            == [("inet", PHONE, 16)])
    require(path["dst"] == address(target) and path["dev"] == "usb0"
            and ("prefsrc" in path or "from" in path)
            and path.get("prefsrc", PHONE) == PHONE and path.get("from", PHONE) == PHONE
            and path.get("type", "unicast") == "unicast"
            and "gateway" not in path and "via" not in path)


def check_route(target):
    def ip(*args):
        return json.loads(subprocess.check_output(
            ["/usr/bin/ip", "-j", *args], stdin=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, timeout=3))
    route_ok(ip("-4", "addr", "show", "dev", "usb0"), ip("-4", "route", "get", address(target)),
             ip("-4", "route", "show", "default"), ip("-6", "route", "show", "default"), target)


def pin_favorite():
    from gi.repository import Gio
    item = Gio.DesktopAppInfo.new(APP)
    require(item and item.get_filename() == "/usr/share/applications/" + APP)
    settings = Gio.Settings.new("sm.puri.phosh")
    require(Gio.Settings.new("org.gnome.desktop.screensaver").get_boolean("lock-enabled"))
    original = settings.get_strv("favorites")
    if APP not in original:
        require(settings.set_strv("favorites", [APP] + original))
        Gio.Settings.sync()
    require(APP in settings.get_strv("favorites"))


def parse_config(data):
    require(len(data) <= 512)
    config = json.loads(data, object_pairs_hook=parse_pairs)
    require(isinstance(config, dict) and set(config) == {"host", "peer"})
    address(config["host"])
    identity(config["peer"])
    return config


def provision(runtime):
    config = parse_config(sys.stdin.buffer.read(513))
    host, peer = address(config["host"]), identity(config["peer"])
    check_route(host)
    key = runtime / "identity"
    # Regenerate only under the exclusive session lock. The host never
    # receives the secret key or any other contents of the user runtime.
    with tempfile.TemporaryDirectory(dir=runtime) as tmp:
        new = Path(tmp) / "identity"
        public = keygen(BINARY, new)
        require(public != peer)
        pair = Path(tmp) / "peer.json"
        pair.write_text(json.dumps({"host": host, "peer": peer}), encoding="ascii")
        pin_favorite()
        new.replace(key)
        pair.replace(runtime / "peer.json")
    print(public, flush=True)


def main():
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    os.umask(0o077)
    root = Path("/run/user/1000")
    require(os.geteuid() == 1000 and os.environ.get("XDG_RUNTIME_DIR") == str(root))
    private(root, 0o700)
    runtime = root / "akita-iroh-check"
    runtime.mkdir(mode=0o700, exist_ok=True)
    private(runtime, 0o700)
    with os.fdopen(
            os.open(runtime / "lock", os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW |
                    os.O_NONBLOCK, 0o600), "wb") as lock:
        private(runtime / "lock", 0o600, 0)
        publishing = sys.argv[1:] == ["--pair"]
        fcntl.flock(lock, (fcntl.LOCK_EX if publishing else fcntl.LOCK_SH) | fcntl.LOCK_NB)
        if publishing:
            return provision(runtime)
        require(sys.argv[1:] in ([], ["--check"]))
        path = runtime / "peer.json"
        size = path.lstat().st_size
        require(0 < size <= 512)
        private(path, 0o600, size)
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
            config = parse_config(stream.read(513))
        check_route(config["host"])
        key = runtime / "identity"
        private(key, 0o600, 32)
        argv = command(BINARY, key, config["peer"], config["host"], phone=True)
        pcm = (HERE / "synthetic.pcm").read_bytes()
        require(len(pcm) == 160000)
        from synthetic import SyntheticVoice
        from app import run
        import voice
        voice._opus()
        if sys.argv[1:]:
            print("AKITA_IROH_CHECK_READY")
            return
        return run(argv, lambda send, error: SyntheticVoice(send, error, pcm))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, RuntimeError, ValueError, TypeError, ImportError, KeyError, subprocess.SubprocessError):
        raise SystemExit("Check the USB cable and start a new Iroh Check session on the Mac.") from None
