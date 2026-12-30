# SPDX-License-Identifier: GPL-2.0-only
"""Files in the handset user's temporary home, with cooperative edit checks."""

from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
import stat
import unicodedata

HOME = Path("/home/handset")
FOLDERS = ("Documents", "Pictures", "Downloads", "Music", "Videos", "Contacts")
MAX_BYTES = 8 << 20
MAX_FILES = 512
DIRECTORY = os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW
READ_FILE = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_NOCTTY


def require(ok):
    if not ok:
        raise ValueError("Unsupported name, size, ownership or file revision")


def valid(name):
    return (isinstance(name, str) and bool(name) and name.strip() == name and not name.startswith(".")
            and "/" not in name and "\\" not in name
            and not any(unicodedata.category(c) in {"Cc", "Cf", "Cs", "Zl", "Zp"} for c in name)
            and len(name.encode("utf-8")) <= 100)


@contextmanager
def directory(name, parent=None):
    fd = os.open(name, DIRECTORY, dir_fd=parent)
    try:
        meta = os.fstat(fd)
        require(meta.st_uid == os.geteuid() and not meta.st_mode & 0o022)
        yield fd
    finally:
        os.close(fd)


def regular(meta):
    return stat.S_ISREG(meta.st_mode) and meta.st_nlink == 1 and meta.st_uid == os.geteuid()


def lookup(fd, name):
    meta = os.stat(name, dir_fd=fd, follow_symlinks=False)
    require(regular(meta))
    return meta


def checked_read(folder, name, limit):
    before = lookup(folder, name)
    require(before.st_size <= limit)
    with os.fdopen(os.open(name, READ_FILE, dir_fd=folder), "rb") as src:
        info = os.fstat(src.fileno())
        require(regular(info) and os.path.samestat(before, info))
        data = src.read(limit + 1)
        after = lookup(folder, name)
        require(len(data) == info.st_size == after.st_size <= limit and os.path.samestat(info, after)
                and info.st_mtime_ns == after.st_mtime_ns)
        return data


def entries(folder):
    files = []
    with os.scandir(folder) as listing:
        for index, item in enumerate(listing):
            require(index < MAX_FILES)
            if not valid(item.name):
                continue
            try:
                if regular(item.stat(follow_symlinks=False)):
                    files.append(item.name)
            except FileNotFoundError:
                pass
    return sorted(files, key=str.casefold)


class Storage:
    def __init__(self, folder, *, home=HOME):
        require(folder in FOLDERS and home.is_absolute() and home.resolve(strict=True) == home)
        self.home, self.folder = home, folder

    @contextmanager
    def locked(self, change=False):
        with directory(self.home) as home:
            try:
                os.mkdir(self.folder, 0o700, dir_fd=home)
            except FileExistsError:
                pass
            with directory(self.folder, home) as fd:
                # Only cooperating editors take this lock. Avoid hanging the
                # touch UI behind a long operation in another process.
                fcntl.flock(fd, (fcntl.LOCK_EX if change else fcntl.LOCK_SH) | fcntl.LOCK_NB)
                yield fd

    def names(self):
        with self.locked() as folder:
            return entries(folder)

    def size(self, name):
        require(valid(name))
        with self.locked() as folder:
            return lookup(folder, name).st_size

    def read(self, name, limit=65536):
        require(valid(name) and type(limit) is int and 0 <= limit <= MAX_BYTES)
        with self.locked() as folder:
            return checked_read(folder, name, limit)

    def save(self, name, data, *, previous=None):
        require(valid(name) and type(data) is bytes and len(data) <= MAX_BYTES)
        require(previous is None or (type(previous) is bytes and len(previous) <= MAX_BYTES))
        with self.locked(change=True) as folder:
            if previous is None:
                require(len(entries(folder)) < MAX_FILES)
            staging = ".pending-" + os.urandom(16).hex()
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
            fd = os.open(staging, flags, 0o600, dir_fd=folder)
            try:
                with os.fdopen(fd, "wb") as out:
                    require(out.write(data) == len(data))
                if previous is None:
                    # A concurrent create cannot turn this into an overwrite.
                    os.link(staging, name, src_dir_fd=folder, dst_dir_fd=folder, follow_symlinks=False)
                else:
                    require(checked_read(folder, name, len(previous)) == previous)
                    os.replace(staging, name, src_dir_fd=folder, dst_dir_fd=folder)
                    return
            finally:
                try:
                    os.unlink(staging, dir_fd=folder)
                except FileNotFoundError:
                    pass

    def delete(self, name, previous):
        require(valid(name) and type(previous) is bytes and len(previous) <= MAX_BYTES)
        with self.locked(change=True) as folder:
            require(checked_read(folder, name, len(previous)) == previous)
            os.unlink(name, dir_fd=folder)
