#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Export desktop apps from the same clean Manjaro stage as the compact image.

Run only on a quiescent, disposable apps stage. The output is a tar stream
for mksquashfs. Never walk a personal home or an installed host system.
"""
import hashlib
import io
import os
from pathlib import Path
import posixpath
import re
import runpy
import stat
import sys
import tarfile

HERE = Path(__file__).resolve().parent
APPS = runpy.run_path(str(HERE.parents[1] / "apps/profile.py"))["APPS"]
BASE = runpy.run_path(str(HERE.parent / "select_root.py"))
# Only these launchers and supporting command line programs. Keep the
# compact policy for shells, login tools, Wi-Fi, kernel modules and chat.
PROGRAMS = set("""
phosh-mobile-settings epiphany nautilus kgx gnome-control-center gnome-calculator gnome-text-editor
bijiben chatty gnome-contacts gnome-maps gnome-calls snapshot loupe gnome-music com.github.rafostar.Clapper
gnome-clocks gnome-calendar gnome-characters evince gnome-system-monitor
gapplication gjs gjs-console bwrap xdg-dbus-proxy xdg-user-dir xdg-user-dirs-update tracker3
gio gst-inspect-1.0 gst-launch-1.0 gnome-thumbnail-font gnome-epub-thumbnailer baresip
""".split())
LIBS = set("""
alsa-lib at-spi-bus-launcher at-spi2-registryd bijiben-shell-search-provider calls clapper-1.0
com.github.rafostar.Clapper dconf-service dri enchant-2 epiphany epiphany-search-provider
epiphany-webapp-provider evince evinced evolution-addressbook-factory evolution-addressbook-factory-subprocess
evolution-calendar-factory evolution-calendar-factory-subprocess evolution-data-server evolution-source-registry
evolution-user-prompter farstream-0.2 folks gconv gdk-pixbuf-2.0 gio gio-launch-desktop
girepository-1.0 gjs glycin-loaders gnome-calculator-search-provider gnome-contacts
gnome-contacts-search-provider gnome-control-center-search-provider gnome-maps gnome-system-monitor
grilo-0.3 gstreamer-1.0 gtk-3.0 gtk-4.0 gvfs gvfsd gvfsd-archive gvfsd-metadata gvfsd-recent gvfsd-trash
icu libcamera libgweather-4 libical libpeas-1.0 libproxy libv4l nautilus org.gnome.Characters
p11-kit-trust.so phosh-mobile-settings pipewire-0.3 samba
pkcs11 pulseaudio purple-2 spa-0.2 totem-pl-parser tracker-3.0 tracker-extract-3 tracker-miner-fs-3
tracker-miner-fs-control-3 tracker-miners-3.0 tracker-writeback-3 tracker-xdg-portal-3 tracker3
vte-urlencode-cwd webkit2gtk-4.1 webkitgtk-6.0 wireplumber-0.4 xdg-desktop-portal xdg-desktop-portal-gtk
xdg-document-portal xdg-permission-store xkbcommon
""".split())
SHARE = set("""
X11 alsa alsa-card-profile baresip bijiben com.github.rafostar.Clapper drirc.d enchant-2 epiphany evince
evolution-data-server farstream ffmpeg file fontconfig gjs-1.0 glvnd glycin-loaders gnome-bluetooth-3.0
gnome-control-center gnome-maps gnome-system-monitor gnome-text-editor grilo-plugins gst-plugins-base
gstreamer-1.0 gtk-3.0 gtk-4.0 gtksourceview-5 gvfs icons icu iso-codes libcamera libdrm libgweather-4
libthai libwacom mime nautilus org.gnome.Characters org.gnome.Music pipewire pixmaps poppler
snapshot sounds spa-0.2 terminfo themes thumbnailers tracker3 tracker3-miners wireplumber xdg-desktop-portal
zoneinfo
""".split())
LOCAL = {"usr/local/bin/akita-dialer", "usr/local/share/akita/start/index.html",
         "usr/local/share/applications/org.gnome.Epiphany.desktop",
         "usr/local/share/applications/org.gnome.Notes.desktop"}
LOCAL.update("usr/local/lib/akita/dialer/" + name + ".py" for name in
             ("app", "backend", "call_events", "safety", "virtual_account"))
SIP = {"usr/lib/baresip/modules/" + name + ".so" for name in
       ("account", "alsa", "dtls_srtp", "g711", "menu", "opus", "stdio", "uuid")}
USER_SERVICES = re.compile(
    r"(evolution-(addressbook-factory|calendar-factory|source-registry|user-prompter)|gvfs-(daemon|metadata)|"
    r"tracker-(extract-3|miner-fs-3|miner-fs-control-3|writeback-3|xdg-portal-3)|xdg-desktop-portal(-gtk)?|"
    r"xdg-document-portal|xdg-permission-store)\.service")
LAUNCHERS = {name + ".desktop" for name in (*APPS, "org.akita.Calls")}
# Include only the three generated samples, never arbitrary media.
SAMPLES = {
    "Music/Dawn-Check.flac": "873163b8ddff9c10cd66306f67d3e63362430859f0ddbb52744e8f49288f32b4",
    "Pictures/Jade-Summit.png": "33107d787f4ff66d25632baa227dcc145ce65c6bdc700a09b4ad780dfd753b1c",
    "Videos/Morning-Tide.webm": "01eca7070c27d32499ef4995c155fcbce258faae22750c704de79a579020f225",
}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def selected(name):
    if (" -> " in name or any(not p or p.startswith(".") or p.strip() != p or p == "__pycache__"
                             for p in name.split("/"))
            or not name.isprintable() or name.endswith((".pyc", ".a", ".la", ".key", ".pem"))):
        return False
    if name in LOCAL | SIP:
        return True
    parts = name.split("/")
    if len(parts) < 3 or parts[0] != "usr":
        return False
    folder, top = parts[1:3]
    if folder == "bin":
        return len(parts) == 3 and top in PROGRAMS
    if folder == "lib":
        if top == "dri":
            return len(parts) == 4 and parts[3] in (
                "swrast_dri.so", "kms_swrast_dri.so", "virtio_gpu_dri.so", "zink_dri.so")
        if top == "python3.11":
            return len(parts) >= 4 and (parts[3] != "site-packages" or
                                       len(parts) >= 5 and parts[4] in ("gi", "cairo", "gnomemusic"))
        if top == "systemd":
            return len(parts) == 5 and parts[3] == "user" and bool(USER_SERVICES.fullmatch(parts[4]))
        if len(parts) == 3 and re.fullmatch(r"lib[^/]+\.so(\.[A-Za-z0-9_.-]+)?", top):
            return not top.startswith(("libgo.so", "libtsan.so", "libPyImath", "libasan.so", "liblsan.so"))
        return top in LIBS
    if folder == "share":
        if top == "applications":
            return len(parts) == 4 and (parts[3] in LAUNCHERS or bool(
                re.fullmatch(r"gnome-[a-z-]+-panel\.desktop", parts[3])))
        if top == "dbus-1":
            return len(parts) == 5 and parts[3] == "services" and bool(re.fullmatch(
                r"(com\.github\.rafostar\.Clapper|org\.gnome\.(Calculator|Calls|Calendar|Characters|Console|"
                r"Contacts|Epiphany|Loupe|Maps|Nautilus|Notes|Settings|TextEditor|clocks|evince|evolution)"
                r"[A-Za-z0-9.-]*|org\.freedesktop\.(Tracker3|FileManager1|portal|impl\.portal)[A-Za-z0-9.-]*|"
                r"org\.gtk\.vfs\.(Daemon|Metadata))\.service", parts[4]))
        if top == "fonts":
            return bool(re.fullmatch(
                r"usr/share/fonts/noto/Noto(ColorEmoji|Sans(Khmer|Arabic|Symbols2)?-(Bold|Regular)|Serif-Regular)\.ttf",
                name))
        return top in SHARE
    return False


def link(name, target):
    require(target and target.isprintable(), "Empty or invalid link")
    parent = posixpath.dirname(name)
    dest = posixpath.normpath(posixpath.join(parent, target))
    if dest.startswith("/usr/"):
        dest = dest[1:]
    require(selected(dest) and dest.startswith("usr/") and dest != name, "Link outside app selection")
    return posixpath.relpath(dest, parent)


def files(root):
    require(root.is_absolute() and root.name == "root" and root.resolve(strict=True) == root
            and root != Path("/root"), "Expected an absolute, unlinked apps stage")
    for name in ("etc/systemd/system/akita-access.service", "usr/local/share/akita/start/index.html",
                 f"usr/lib/modules/{BASE['RELEASE']}/modules.dep"):
        source = root / name
        require(source.is_file() and source.resolve(strict=True) == source, "Expected matching clean apps stage")
    skip = set(BASE["manifest"]())
    keep = []
    for directory, dirs, names in os.walk(root / "usr", followlinks=False):
        folder = Path(directory)
        prefix = folder.relative_to(root).as_posix()
        if prefix == "usr":
            dirs[:] = [d for d in dirs if d in ("bin", "lib", "local", "share")]
        elif prefix == "usr/lib":
            dirs[:] = [d for d in dirs if d in LIBS | {"python3.11", "systemd", "baresip"}]
        elif prefix == "usr/share":
            dirs[:] = [d for d in dirs if d in SHARE | {"fonts", "applications", "dbus-1"}]
        elif prefix == "usr/local":
            dirs[:] = [d for d in dirs if d in ("lib", "share", "bin")]
        info = folder.lstat()
        require(stat.S_ISDIR(info.st_mode) and info.st_uid == 0 and not info.st_mode & 0o022, "Unsafe stage directory")
        for item in names + [d for d in dirs if (folder / d).is_symlink()]:
            name = f"{prefix}/{item}"
            if name not in skip and selected(name):
                keep.append(name)
    for name in LOCAL | SIP | {"usr/bin/baresip"} | {"usr/share/applications/" + item for item in LAUNCHERS}:
        require(name in keep, "Missing desktop component " + name)
    return sorted(keep)


def add(stream, source, name, sample=None):
    meta = source.lstat()
    require(not meta.st_mode & 0o6000 and meta.st_uid == (1000 if sample else 0), "Unexpected owner or mode")
    item = tarfile.TarInfo(name)
    if stat.S_ISLNK(meta.st_mode) and not sample:
        dest = link(name, os.readlink(source))
        item.type, item.mode, item.linkname = tarfile.SYMTYPE, 0o777, dest
        stream.addfile(item)
        return
    require(stat.S_ISREG(meta.st_mode) and not meta.st_mode & 0o022 and meta.st_size <= 160 << 20,
            "Expected an immutable package file")
    item.mode, item.size = (0o755 if meta.st_mode & 0o111 else 0o644), meta.st_size
    fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as f:
        require(os.fstat(fd) == meta, "Source changed during export")
        if sample:
            require(meta.st_size <= 8 << 20 and hashlib.file_digest(f, "sha256").hexdigest() == sample,
                    "Unrecognized sample. Regenerate the samples or omit --samples")
            f.seek(0)
        stream.addfile(item, f)


def pack(root, stream, *, samples=False):
    keep = files(root)
    with tarfile.open(fileobj=stream, mode="w|", format=tarfile.GNU_FORMAT, bufsize=1 << 20) as tar:
        for name in keep:
            add(tar, root / name, name)
        if samples:
            for name, digest in SAMPLES.items():
                src = root / "home/handset" / name
                require(src.resolve(strict=True) == src, "Linked sample path")
                add(tar, src, "samples/" + name, digest)
        marker = b"akita-apps-1\n"
        item = tarfile.TarInfo("format")
        item.size = len(marker)
        tar.addfile(item, io.BytesIO(marker))
    return len(keep)


if __name__ == "__main__":
    if (len(sys.argv) not in (2, 3) or sys.argv[2:] not in ([], ["--samples"]) or os.getuid() != 0
            or os.geteuid() != 0 or sys.stdout.isatty()):
        sys.exit("Use the ARM lab builder and pipe its output to mksquashfs")
    try:
        count = pack(Path(sys.argv[1]), sys.stdout.buffer, samples=bool(sys.argv[2:]))
    except (ValueError, OSError, tarfile.TarError) as error:
        sys.exit(f"App pack refused. {error}")
    print(f"Exported {count} app files.", file=sys.stderr)
