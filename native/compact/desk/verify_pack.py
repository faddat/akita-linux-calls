# SPDX-License-Identifier: GPL-2.0-only
"""Check a pinned desktop SquashFS before staging. Never mount or extract it."""
from contextlib import ExitStack
import hashlib
import io
import os
from pathlib import Path
import posixpath
import re
import runpy
import select
import stat
import subprocess
import sys
import time


# Load only the repository's generator policy. The archive is always data.
PACK = runpy.run_path(str(Path(__file__).with_name("pack.py")))
BASE = PACK["BASE"]
MARKER = b"akita-apps-1\n"
SAMPLES = {"samples/" + name: digest for name, digest in PACK["SAMPLES"].items()}
DESKTOPS = {"usr/share/applications/" + name for name in PACK["LAUNCHERS"]}
PROGRAMS = {"usr/bin/" + name for name in """
phosh-mobile-settings epiphany nautilus kgx gnome-control-center gnome-calculator gnome-text-editor
bijiben chatty gnome-contacts gnome-maps gnome-calls snapshot loupe gnome-music com.github.rafostar.Clapper
gnome-clocks gnome-calendar gnome-characters evince gnome-system-monitor baresip
""".split()}
ALIASES = {
    "usr/bin/gnome-characters": "../share/org.gnome.Characters/org.gnome.Characters",
    "usr/bin/gnome-maps": "../share/gnome-maps/org.gnome.Maps",
}
DIRECTORY, REGULAR, EXECUTABLE, LINK = "drwxr-xr-x", "-rw-r--r--", "-rwxr-xr-x", "lrwxrwxrwx"
LINE = re.compile(rb"([dl-][rwx-]{9}) +0 */ *0 +([0-9]{1,12}) +[0-9]{4}-[0-9]{2}-[0-9]{2} "
                  rb"[0-9]{2}:[0-9]{2} squashfs-root(?:/(.+))?")
MIB = 1 << 20


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def inspect(fd, limit, member=None, *, program="unsquashfs"):
    """Use a pinned descriptor and bound output while the tool is running."""
    source = ("/dev/fd/" if sys.platform == "darwin" else "/proc/self/fd/") + str(fd)
    options = ["-lln", source] if member is None else ["-cat", source, member]
    os.lseek(fd, 0, os.SEEK_SET)
    deadline = time.monotonic() + 60
    data = bytearray()
    with subprocess.Popen(
        [program, "-no-progress", "-processors", "1", *options],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        pass_fds=(fd,), cwd="/", bufsize=0, env={"LC_ALL": "C", "TZ": "UTC", "PATH": os.defpath},
    ) as proc:
        try:
            while True:
                left = deadline - time.monotonic()
                require(left > 0 and select.select([proc.stdout], [], [], left)[0],
                        "App pack inspection timed out")
                chunk = proc.stdout.read(min(128 << 10, limit + 1 - len(data)))
                if not chunk:
                    break
                data.extend(chunk)
                require(len(data) <= limit, "Oversized app pack inspection output")
            require(proc.wait(timeout=max(0, deadline - time.monotonic())) == 0,
                    "App pack inspection failed")
        finally:
            if proc.poll() is None:
                proc.kill()
    return data


def listing(data):
    """Check numeric -lln output against the exact file and link selection."""
    base = set(BASE["manifest"]())
    base_dirs = {path.rpartition("/")[0] for path in base} | BASE["DIRS"]
    files, directories, parents = {}, set(), set()
    require(data.endswith(b"\n"), "Incomplete app inventory")
    for record in io.BytesIO(data):
        line = record[:-1]
        require(len(line) <= 8400 and len(files) + len(directories) < 200_000,
                "Oversized app inventory")
        match = LINE.fullmatch(line)
        require(match, "Invalid app inventory or ownership")
        mode = match[1].decode("ascii")
        size = int(match[2])
        text = (match[3] or b"").decode("utf-8")
        name, arrow, target = text.partition(" -> ")
        require(name not in files and name not in directories and (name or not text)
                and bool(arrow) == (mode == LINK) and " -> " not in target, "Ambiguous app path")
        if name:
            require(name.isprintable() and len(name.encode()) < 4096
                    and all(part and part.strip() == part and part not in (".", "..")
                            and len(part.encode()) <= 255 for part in name.split("/")),
                    "Invalid app path")
            parents.add(name.rpartition("/")[0])
        if mode == DIRECTORY:
            require(name not in base or name in base_dirs, "Directory would shadow a base file")
            directories.add(name)
            continue
        require(name and name not in base, "App file would shadow the base")
        if name == "format" or name in SAMPLES:
            limit = len(MARKER) if name == "format" else 8 * MIB
            require(mode == REGULAR and 0 < size <= limit, "Unexpected marker or sample entry")
        else:
            require(PACK["selected"](name), "File outside app selection")
            if mode == LINK:
                require(0 < size == len(target.encode()) < 4096 and not target.startswith("/")
                        and PACK["link"](name, target) == target
                        and posixpath.basename(name) != target, "Invalid app symlink")
            else:
                require(mode in (REGULAR, EXECUTABLE) and size <= 160 * MIB, "Invalid app file")
        files[name] = (mode, size, target)
    # pack.py emits only files. SquashFS creates exactly their parent directories.
    require(parents == directories and "" in directories, "Unexpected or missing app directory")
    for name in DESKTOPS | PACK["LOCAL"]:
        expected = EXECUTABLE if name == "usr/local/bin/akita-dialer" else REGULAR
        require(name in files and files[name][0] == expected and files[name][1], "Missing app component")
    for program in PROGRAMS | PACK["SIP"]:
        if program in ALIASES:
            target = ALIASES[program]
            require(program in files and files[program][2] == target, "Unexpected app alias")
            program = posixpath.normpath(posixpath.join("usr/bin", target))
        require(program in files and files[program][0] == EXECUTABLE and files[program][1],
                "Missing app executable")
    require("format" in files and files["format"][1] == len(MARKER), "Missing app format")
    require(not files.keys() & SAMPLES.keys() or SAMPLES.keys() <= files.keys(), "Partial sample set")
    return files


def snapshot(info):
    # Ignore atime, which can change during verification.
    return (info.st_dev, info.st_ino, info.st_nlink, info.st_mode, info.st_uid, info.st_gid,
            info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def verify(path: Path, digest: str, *, program="unsquashfs") -> bytes:
    require(isinstance(path, Path) and path.anchor == "/" and path.name not in ("", ".."),
            "Expected an absolute app pack path")
    require(isinstance(digest, str) and re.fullmatch("[0-9a-f]{64}", digest), "Invalid app pack digest")
    with ExitStack() as stack:
        parent = BASE["open_path"](stack, path.parent)
        info = os.stat(path.name, dir_fd=parent, follow_symlinks=False)
        uid = os.geteuid()
        sudo = os.environ.get("SUDO_UID", "")
        require(info.st_uid == uid or (uid == 0 and sudo == str(info.st_uid)),
                "Unexpected app pack owner")
        require(info.st_mode == stat.S_IFREG | 0o600 and info.st_nlink == 1
                and MIB <= info.st_size <= 768 * MIB, "Expected a private regular app pack")
        fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        stream = stack.enter_context(os.fdopen(fd, "rb"))
        require(snapshot(os.fstat(fd)) == snapshot(info), "App pack changed before reading")
        magic = stream.read(4)
        require(magic == b"hsqs", "Expected a SquashFS app pack")
        actual = hashlib.sha256(magic)
        remaining = info.st_size - 4
        while remaining:
            chunk = stream.read(min(MIB, remaining))
            require(chunk, "Incomplete app pack")
            actual.update(chunk)
            remaining -= len(chunk)
        require(not stream.read(1) and actual.hexdigest() == digest, "App pack digest mismatch")
        files = listing(inspect(fd, 48 * MIB, program=program))
        require(inspect(fd, len(MARKER), "format", program=program) == MARKER, "Unexpected app format")
        if SAMPLES.keys() <= files.keys():
            for name, expected in SAMPLES.items():
                size = files[name][1]
                contents = inspect(fd, size, name, program=program)
                require(len(contents) == size and hashlib.sha256(contents).hexdigest() == expected,
                        "Unexpected app sample")
        require(snapshot(os.fstat(fd)) == snapshot(info) == snapshot(path.lstat())
                and path.resolve(strict=True) == path, "App pack changed during verification")
    return f"{info.st_size} {digest}\n".encode("ascii")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("Usage: verify_pack.py ABSOLUTE_SQUASHFS TRUSTED_SHA256")
    try:
        sys.stdout.buffer.write(verify(Path(sys.argv[1]), sys.argv[2]))
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        sys.exit(f"App pack refused. {error}")
