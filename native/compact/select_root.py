#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Select a compact display-6 RAM root from an offline Manjaro ARM stage.

Run python3 -IB native/compact/select_root.py SOURCE DEST as root on Linux (3.11+ Python).
Use a trusted, quiescent, extracted root with its matching pack-root.sh modules.
DEST must be absent under a root-owned 0700 directory outside SOURCE.
The manifest pins paths, not package contents. No guest executable is run.
"""

from contextlib import contextmanager, ExitStack
from hashlib import sha256
import os
from pathlib import Path
import re
import shutil
import stat
import sys


LIST = Path(__file__).with_name("seat4.list")
DIGEST = "df657c0fe8fcafa10e7f66244af3366a6807079ed11e53a971be63792d559920"
RELEASE = "7.3.0-rc6-akita-lab2-03014b76-display330-tmu"
MODULES = f"usr/lib/modules/{RELEASE}"
PIXBUF = "usr/lib/gdk-pixbuf-2.0/2.10.0"
SVG = PIXBUF + "/loaders/libpixbufloader-svg.so"
CACHE = PIXBUF + "/loaders.cache"
UNITS = "etc/systemd/system/"
MASKS = {UNITS + unit for unit in (
    "NetworkManager.service", "ModemManager.service", "wpa_supplicant.service",
    "sshd.service", "sshd.socket", "systemd-networkd.service", "systemd-resolved.service",
)}
LINKS = {name: "/dev/null" for name in MASKS}
LINKS[UNITS + "default.target"] = "/usr/lib/systemd/system/multi-user.target"
# Preserve the historical list literally, including the two backslash escapes.
# The host-free profile has neither the voice client nor a remote login service.
OMIT = {
    "usr/local/bin/akita-iroh", "usr/local/lib/akita/iroh",
    "usr/local/lib/akita/iroh/session.py", "usr/local/lib/akita/iroh/voice.py",
    "usr/bin/sshd", "etc/pam.d/sshd", "usr/lib/tmpfiles.d/openssh.conf",
    "usr/local/lib/akita/akita-access", UNITS + "akita-access.service",
    UNITS + "multi-user.target.wants/akita-access.service",
}
SETID = {"usr/bin/unix_chkpwd": 0o6755, "usr/bin/passwd": 0o4755,
         "usr/bin/mount": 0o4755, "usr/bin/umount": 0o4755}
EMPTY = {"etc/machine-id", "etc/resolv.conf"}
# Even an empty directory can be a destination for a later staging step.
DIRS = {
    "home/handset", "run", "root", "etc/ssh", "proc", "sys", "dev", "tmp", "mnt", "opt",
    "usr/local/lib/akita", UNITS + "multi-user.target.wants",
    # Empty in the compact base. The optional app layer adds MIME definitions.
    *("usr/share/mime/" + name for name in (
        "application", "audio", "chemical", "font", "image", "inode", "message", "model",
        "multipart", "packages", "text", "video", "x-content", "x-epoc")),
}
ACCOUNTS = {"etc/shadow", "etc/gshadow"}
SPECIAL = EMPTY | ACCOUNTS | {CACHE, "usr/lib/os-release", "etc/passwd"}
NEEDED = SPECIAL | set(SETID) | {
    SVG, "usr/lib/libstdc++.so.6.0.30", "usr/lib/systemd/system/phosh.service",
    MODULES + "/modules.dep", "usr/bin/python3.11", "usr/lib/phosh/phosh",
}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def manifest():
    with open(LIST, "rb", opener=lambda p, flags: os.open(p, flags | os.O_NOFOLLOW | os.O_NONBLOCK)) as src:
        data = src.read(151175)
    require(sha256(data).hexdigest() == DIGEST, "Unexpected seat4.list digest")
    lines = data.decode("ascii").split("\n")
    require(lines.pop() == "" and len(lines) == 3462 and sorted(set(lines)) == lines,
            "Expected 3462 sorted literal paths")
    require(OMIT <= set(lines), "Unexpected compact exclusions")
    return [name for name in lines if name not in OMIT]


def path_tree(names):
    # Every parent must have its own earlier record. No filesystem enumeration.
    nodes = {"": {}}
    for name in names:
        parent, _, leaf = name.rpartition("/")
        require(name not in nodes and parent in nodes and not name.startswith("/")
                and leaf not in {".", ".."} and re.fullmatch(r"(?:[a-zA-Z0-9_@.+-]|\\x2d)+", leaf),
                "Invalid or unordered selection path")
        nodes[parent][leaf] = nodes[name] = {}
    return nodes[""]


def lock_accounts(data, shadow):
    """Refuse unlocked login records. Never transfer existing password material."""
    require(data.endswith(b"\n") and b"\x00" not in data and b"\r" not in data,
            "Malformed account database")
    lines, names = [], set()
    for line in data[:-1].split(b"\n"):
        fields = line.split(b":")
        require(len(fields) == (9 if shadow else 4) and fields[0] and fields[0] not in names,
                "Malformed account record")
        names.add(fields[0])
        if shadow:
            require(fields[1].startswith((b"!", b"*")), "Expected locked accounts")
        fields[1] = b"!"
        lines.append(b":".join(fields))
    require({b"root", b"handset"} <= names, "Missing required accounts")
    return b"\n".join(lines) + b"\n"


def svg_cache(data):
    """Keep the original comments and only the complete SVG module entry."""
    lines = data.splitlines(keepends=True)
    first = next((i for i, line in enumerate(lines) if line.startswith(b'"')), len(lines))
    title = f'"/{SVG}"\n'.encode()
    require(all(not line.strip() or line.startswith(b"#") for line in lines[:first])
            and lines.count(title) == 1, "Missing or ambiguous SVG loader")
    block = lines[lines.index(title):]
    require(len(block) >= 5 and block[1].startswith(b'"svg" ') and b'"image/svg+xml"' in block[2]
            and not any(line.startswith(b'"/') for line in block[1:]),
            "Expected SVG as the final loader block")
    return b"".join(lines[:first] + block)


def prepare(name, data):
    if name in ACCOUNTS:
        return lock_accounts(data, name == "etc/shadow")
    if name == CACHE:
        return svg_cache(data)
    if name in EMPTY:
        require(not data, f"Expected empty {name}")
    elif name == "usr/lib/os-release":
        require(re.search(rb'^ID="?manjaro-arm"?$', data, re.M), "Expected Manjaro ARM")
    elif name == "etc/passwd":
        require(re.search(rb"^root:x:0:0:", data, re.M)
                and re.search(rb"^handset:x:1000:1000:[^:]*:/home/handset:", data, re.M),
                "Expected root and handset accounts")
    return data


@contextmanager
def directory(name, parent=None):
    fd = os.open(name, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW, dir_fd=parent)
    try:
        yield fd
    finally:
        os.close(fd)


def open_path(stack, path):
    """Open absolute paths one component at a time without traversing links."""
    fd = stack.enter_context(directory("/"))
    for part in path.parts[1:]:
        require(part != "..", "Parent traversal in staging path")
        fd = stack.enter_context(directory(part, fd))
    return fd


def restore(fd, meta):
    # chown may clear set-ID bits. Restore the original mode afterwards.
    os.fchown(fd, meta.st_uid, meta.st_gid)
    os.fchmod(fd, stat.S_IMODE(meta.st_mode))
    os.utime(fd, ns=(meta.st_atime_ns, meta.st_mtime_ns))


def copy_file(src, dest, leaf, name, meta):
    fd = os.open(leaf, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=src)
    with os.fdopen(fd, "rb") as source:
        current = os.fstat(fd)
        require(stat.S_ISREG(current.st_mode) and os.path.samestat(current, meta), "Source changed")
        flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW
        with os.fdopen(os.open(leaf, flags, 0o600, dir_fd=dest), "wb") as output:
            if name in SPECIAL:
                require(meta.st_size <= 1 << 20, f"Oversized {name}")
                contents = source.read(meta.st_size + 1)
                require(len(contents) == meta.st_size, "Source changed")
                output.write(prepare(name, contents))
            else:
                shutil.copyfileobj(source, output, length=1 << 20)
                require(output.tell() == meta.st_size, "Source changed")
            output.flush()
            restore(output.fileno(), meta)


def copy_list(src, dest, tree, prefix=""):
    for leaf, children in tree.items():
        name = prefix + leaf
        try:
            meta = os.stat(leaf, dir_fd=src, follow_symlinks=False)
        except FileNotFoundError:
            raise ValueError(f"Missing {name} in the {RELEASE} stage") from None
        mode = meta.st_mode
        if children or name in DIRS:
            require(stat.S_ISDIR(mode), f"Expected directory {name}")
        if name == "home/handset":
            require((meta.st_uid, meta.st_gid, stat.S_IMODE(mode)) == (1000, 1000, 0o700),
                    "Expected private handset home")
        if name in NEEDED or name.endswith(".ko"):
            require(stat.S_ISREG(mode) and meta.st_uid == 0 and not mode & 0o022
                    and (name in EMPTY or meta.st_size), f"Invalid required file {name}")
        if name in SETID or (stat.S_ISREG(mode) and mode & 0o6000):
            require((meta.st_uid, meta.st_gid, stat.S_IMODE(mode)) == (0, 0, SETID.get(name)),
                    f"Unexpected privileged file {name}")
        if name in LINKS:
            require(stat.S_ISLNK(mode), f"Expected systemd link {name}")
        if stat.S_ISDIR(mode):
            os.mkdir(leaf, 0o700, dir_fd=dest)
            with directory(leaf, src) as source, directory(leaf, dest) as target:
                copy_list(source, target, children, name + "/")
                restore(target, meta)
        elif stat.S_ISLNK(mode):
            target = os.readlink(leaf, dir_fd=src)
            if name in LINKS:
                require(target == LINKS[name], f"Unexpected systemd link {name}")
            os.symlink(target, leaf, dir_fd=dest)
            os.chown(leaf, meta.st_uid, meta.st_gid, dir_fd=dest, follow_symlinks=False)
            os.utime(leaf, ns=(meta.st_atime_ns, meta.st_mtime_ns), dir_fd=dest, follow_symlinks=False)
        elif stat.S_ISREG(mode):
            copy_file(src, dest, leaf, name, meta)
        else:
            raise ValueError(f"Unsupported file type at {name}")


def select_root(source, destination):
    require(sys.platform == "linux" and os.geteuid() == 0, "Use an offline Linux root builder")
    require(sys.version_info >= (3, 11), "Python 3.11 or newer is required for safe cleanup")
    source, destination = source.absolute(), destination.absolute()
    require(all(p.anchor == "/" and p.name and ".." not in p.parts for p in (source, destination)),
            "Use ordinary non-root paths without parent traversal")
    require(source != destination and destination not in source.parents and source not in destination.parents,
            "Use separate source and destination trees")
    names = manifest()
    tree = path_tree(names)
    with ExitStack() as stack:
        src = open_path(stack, source)
        parent = open_path(stack, destination.parent)
        root, private = os.fstat(src), os.fstat(parent)
        require((root.st_uid, root.st_gid, stat.S_IMODE(root.st_mode)) == (0, 0, 0o755),
                "Expected a root-owned 0755 source root")
        require(private.st_uid == 0 and stat.S_IMODE(private.st_mode) == 0o700,
                "Expected a root-owned 0700 destination parent")
        os.mkdir(destination.name, 0o700, dir_fd=parent)
        try:
            with directory(destination.name, parent) as dest:
                copy_list(src, dest, tree)
                restore(dest, root)
        except BaseException:
            # Only this invocation's newly created tree can be removed.
            shutil.rmtree(destination.name, dir_fd=parent)
            raise
    return len(names)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("Usage: select_root.py SOURCE DEST")
    try:
        count = select_root(Path(sys.argv[1]), Path(sys.argv[2]))
    except (OSError, ValueError) as exc:
        raise SystemExit(f"Compact selection failed. {exc}") from None
    print(f"Selected {count} paths for {RELEASE} with networking masked.")
