# SPDX-License-Identifier: GPL-2.0-only
"""Offline, opt-in chat and media for a fresh apps profile."""

import hashlib
import os
from pathlib import Path
import re
import runpy

NATIVE = Path(__file__).resolve().parents[1]
SOURCE = NATIVE.parent / "iroh/chat/linux"
VERIFY = runpy.run_path(str(NATIVE / "stage-iroh.py"))
CHAT = "org.manjaro.MobileChat"
LAUNCHER = Path("usr/share/applications") / (CHAT + ".desktop")
LIB = Path("usr/local/lib/akita/mm-chat")
EXE = Path("usr/local/bin/mm-chat")
# The desktop launcher keeps chat text-only. The optional voice modules are
# imported only on --voice with a compatible helper. Never install test audio.
ASSETS = ("app.py", "chat.py", "voice_lab.py", "voice_alsa.py", "style.css", CHAT + ".svg")
SAMPLES = {"Music/Dawn-Check.flac": b"fLaC", "Pictures/Jade-Summit.png": b"\x89PNG\r\n\x1a\n",
           "Videos/Morning-Tide.webm": b"\x1aE\xdf\xa3"}
HOME = Path("home/handset")


def inputs(env):
    files = {}
    if "AKITA_CHAT_BINARY" in env or "AKITA_CHAT_SHA256" in env:
        value = env.get("AKITA_CHAT_BINARY", "")
        digest = env.get("AKITA_CHAT_SHA256", "")
        if not value or not re.fullmatch("[0-9a-fA-F]{64}", digest):
            raise ValueError("Set AKITA_CHAT_BINARY and AKITA_CHAT_SHA256 together")
        elf = VERIFY["read_file"](Path(value), 64 << 20, executable=True)
        if digest.lower() != hashlib.sha256(elf).hexdigest():
            raise ValueError("Chat executable digest mismatch")
        VERIFY["check_elf"](elf)
        files[EXE] = elf
        files[LAUNCHER] = VERIFY["read_file"](SOURCE / LAUNCHER.name, 4096)
        for name in ASSETS:
            files[LIB / name] = VERIFY["read_file"](SOURCE / name, 1 << 20)
    if "AKITA_SAMPLE_DIR" in env:
        folder = Path(env["AKITA_SAMPLE_DIR"])
        if (not folder.is_absolute() or folder.resolve(strict=True) != folder or not folder.is_dir()
                or folder.stat().st_mode & 0o022):
            raise ValueError("Expected an absolute sample directory without group or other write access")
        if set(p.name for p in folder.iterdir()) != {Path(p).name for p in SAMPLES}:
            raise ValueError("Only the three generated samples belong in AKITA_SAMPLE_DIR")
        for name, header in SAMPLES.items():
            data = VERIFY["read_file"](folder / Path(name).name, 8 << 20)
            if not data.startswith(header):
                raise ValueError("Unexpected sample format")
            files[HOME / name] = data
    return files


def check_destinations(root, files, *, creating_folders=False):
    """Check the complete bundle before staging and again just before installation."""
    expected = {EXE, LAUNCHER, *(LIB / name for name in ASSETS)} if EXE in files else set()
    if any(HOME in name.parents for name in files):
        expected.update(HOME / name for name in SAMPLES)
    if set(files) != expected:
        raise ValueError("Unexpected app files")
    if os.path.lexists(root / LIB):
        raise ValueError("Use a clean stage for Mobile Chat")
    for name in files:
        dest = root / name
        # profile.verify checks that every planned media folder is absent.
        # Until those folders exist, check their existing parent instead.
        planned = name.parent == LIB or (creating_folders and HOME in name.parents)
        parent = dest.parent.parent if planned else dest.parent
        if (os.path.lexists(dest) or not parent.is_dir() or parent.resolve(strict=True) != parent
                or (HOME not in name.parents and (parent.stat().st_uid or parent.stat().st_mode & 0o022))):
            raise ValueError("Unexpected application destination")


def install(root, files):
    """Called only by profile.stage in the validated private staging tree."""
    check_destinations(root, files)
    if EXE in files:
        (root / LIB).mkdir(mode=0o755)
    for name, data in files.items():
        with (root / name).open("xb") as out:
            out.write(data)
            os.fchmod(out.fileno(), 0o755 if name == EXE else 0o644)
            if HOME in name.parents:
                os.fchown(out.fileno(), 1000, 1000)


if __name__ == "__main__":
    import sys
    if sys.argv[1:] != ["--check"]:
        raise SystemExit("Use --check for a build input check only")
    inputs(os.environ)
