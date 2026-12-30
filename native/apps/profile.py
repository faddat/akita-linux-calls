#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Set up the optional Phosh app profile in a fresh, offline staging root."""

from pathlib import Path
import os
import runpy
import subprocess
import sys

PAYLOAD = runpy.run_path(str(Path(__file__).with_name("payload.py")))
FAVORITES = ("org.gnome.Epiphany", "org.gnome.Nautilus", "org.gnome.Console", "org.gnome.Settings")
APPS = FAVORITES + (
    "mobi.phosh.MobileSettings", "org.gnome.Calculator", "org.gnome.TextEditor", "org.gnome.Notes",
    "sm.puri.Chatty", "org.gnome.Contacts", "org.gnome.Maps", "org.gnome.Calls",
    "org.gnome.Snapshot", "org.gnome.Loupe", "org.gnome.Music", "com.github.rafostar.Clapper",
    "org.gnome.clocks", "org.gnome.Calendar", "org.gnome.Characters", "org.gnome.Evince",
    "gnome-system-monitor",
)
OVERRIDE = "usr/share/glib-2.0/schemas/99_akita-apps.gschema.override"
START = "usr/local/share/akita/start/index.html"
USER = "home/handset"
FOLDERS = ("Desktop", "Documents", "Downloads", "Music", "Pictures", "Videos", "Public", "Templates")
WEBKIT = {"org.gnome.Epiphany": "epiphany", "org.gnome.Notes": "bijiben"}
LAUNCHERS = "usr/local/share/applications"


def check(ok, error):
    if not ok:
        raise ValueError(error)


def settings(chat=False, wifi=False, *, extra=()):
    favorites = [item + ".desktop" for item in FAVORITES]
    visible = [item + ".desktop" for item in APPS] + ["org.akita.Calls.desktop"]
    if chat:
        launcher = PAYLOAD["LAUNCHER"].name
        visible.append(launcher)
        favorites = [launcher, favorites[0], favorites[1], favorites[3]]
    if wifi:
        launcher = "org.manjaro.MobileWifi.desktop"
        visible.append(launcher)
        favorites = [favorites[0], launcher, *favorites[1:3]]
    visible.extend(extra)
    return f"""[sm.puri.phosh]
favorites={favorites!r}
force-adaptive={visible!r}

[sm.puri.phoc]
scale-to-fit=true

[org.gnome.Settings]
last-panel='background'

[org.gnome.nautilus.preferences]
click-policy='single'

[org.gnome.Epiphany]
homepage-url='file:///{START}'
restore-session-policy='crashed'

[org.gnome.Epiphany.web]
remember-passwords=false

[org.gnome.system.location]
enabled=false

[org.gnome.desktop.interface]
color-scheme='prefer-dark'

[org.gnome.desktop.background]
picture-uri=''
picture-uri-dark=''
color-shading-type='vertical'
primary-color='#103b49'
secondary-color='#071522'
"""


def desktop_lines(data):
    lines = data.splitlines()
    first = next((line for line in lines if line.strip() and not line.lstrip().startswith("#")), "")
    check(first == "[Desktop Entry]" and sum(line.strip() == first for line in lines) == 1,
          "Expected one Desktop Entry header")
    return lines


def verify(root):
    check(root.is_absolute() and root.name == "root" and root != Path("/root")
          and root.resolve(strict=True) == root, "Expected a fresh lab staging tree")
    marker = root / "etc/systemd/system/akita-access.service"
    check(marker.is_file() and marker.resolve() == marker, "Missing RAM access service")
    launchers = {}
    for item in APPS:
        path = root / f"usr/share/applications/{item}.desktop"
        check(path.is_file() and path == path.resolve(), "Missing launcher " + item)
        data = path.read_text(encoding="utf-8")
        if item in WEBKIT:
            launchers[path.name] = software_webkit(data, WEBKIT[item])
        else:
            desktop_lines(data)
    for name in ("usr/local/share", str(Path(OVERRIDE).parent), USER):
        path = root / name
        check(path.is_dir() and path.resolve() == path, "Unexpected destination")
    check(not os.path.lexists(root / OVERRIDE) and not os.path.lexists(root / "usr/local/share/akita"),
          "Refusing to overwrite an existing app profile")
    apps = root / LAUNCHERS
    if os.path.lexists(apps):
        check(apps.is_dir() and apps.resolve() == apps, "Unsafe launcher directory")
    check(not any(os.path.lexists(apps / name) for name in launchers), "Existing local WebKit launcher")
    check(not any(os.path.lexists(root / USER / name) for name in FOLDERS), "Existing user folder")
    return launchers


def create(path, data, mode=0o644):
    with path.open("xb") as stream:
        stream.write(data)
        os.fchmod(stream.fileno(), mode)


def software_webkit(data, program):
    # Software Phoc renders both views incorrectly with accelerated compositing.
    # Keep WebKit's sandbox and all original desktop action arguments.
    check(program in WEBKIT.values(), "Unexpected WebKit program")
    lines = desktop_lines(data)
    section = ""
    commands = set()
    for i, line in enumerate(lines):
        if line.lstrip().startswith("["):
            section = line
        key, sep, cmd = line.partition("=")
        if key.strip() not in ("Exec", "DBusActivatable"):
            continue
        check(sep and key == key.strip(), "Unexpected WebKit field")
        if key == "Exec":
            action = section.startswith("[Desktop Action ") and section.endswith("]")
            check((section == "[Desktop Entry]" or action) and section not in commands
                  and (cmd == program or cmd.startswith(program + " ")), "Unexpected WebKit command")
            lines[i] = "Exec=/usr/bin/env WEBKIT_DISABLE_COMPOSITING_MODE=1 " + cmd
            commands.add(section)
        else:
            lines[i] = "DBusActivatable=false"
    check("[Desktop Entry]" in commands, "Missing WebKit launcher")
    return ("\n".join(lines) + "\n").encode()


def stage(root):
    launchers = verify(root)
    files = PAYLOAD["inputs"](os.environ)
    home = root / USER
    check(home.stat().st_uid == home.stat().st_gid == 1000, "Missing lab user")
    PAYLOAD["check_destinations"](root, files, creating_folders=True)
    page = (Path(__file__).parent / "start/index.html").read_bytes()
    start = root / START
    for directory in (start.parent.parent, start.parent):
        directory.mkdir(mode=0o755)
    create(start, page)
    apps = root / LAUNCHERS
    apps.mkdir(mode=0o755, exist_ok=True)
    check(apps.is_dir() and apps.resolve() == apps, "Unsafe launcher directory")
    for name, data in launchers.items():
        create(apps / name, data)
    create(root / OVERRIDE, settings(PAYLOAD["EXE"] in files).encode("ascii"))
    for folder in FOLDERS:
        path = home / folder
        path.mkdir(mode=0o700)
        os.chown(path, 1000, 1000)
    PAYLOAD["install"](root, files)
    command = ["chroot", str(root)]
    subprocess.run(command + ["/usr/bin/glib-compile-schemas", "--strict",
                              "/usr/share/glib-2.0/schemas"], check=True)
    # The feedbackd package's hook runs before stage-root creates UID 1000.
    subprocess.run(command + ["/usr/bin/usermod", "-aG", "feedbackd", "handset"], check=True)
    print(f"Staged {len(APPS)} mobile launchers and a local start page. "
          f"Chat {PAYLOAD['EXE'] in files}. Samples {'AKITA_SAMPLE_DIR' in os.environ}.")


if __name__ == "__main__":
    if len(sys.argv) != 2 or os.geteuid() != 0:
        raise SystemExit("Use stage-root.sh with AKITA_DESKTOP=apps on the ARM builder.")
    os.umask(0o022)
    stage(Path(sys.argv[1]))
