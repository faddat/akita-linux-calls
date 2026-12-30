# SPDX-License-Identifier: GPL-2.0-only
"""Optional pre-login app layer. A failed transfer leaves the compact desktop."""
from contextlib import ExitStack
import hashlib
import os
from pathlib import Path
import re
import resource
import select
import socket
import stat
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
if __name__ == "__main__":
    sys.path.insert(0, str(HERE))
    import link
    import transfer
else:
    from . import link, transfer


RUN = Path("/run/akita")
WORK = RUN / "apps"
IMAGE = WORK / "apps.sqfs"
LAYER = WORK / "layer"
USR = Path("/usr")
PORT = 24829
ASSETS = ("Music/Dawn-Check.flac", "Videos/Morning-Tide.webm", "Pictures/Jade-Summit.png")
HOME = Path("/home/handset")


def require(ok):
    if not ok:
        raise ValueError("App pack unavailable")


def spec(path):
    meta = path.lstat()
    require(path.resolve(strict=True) == path and meta.st_uid == meta.st_gid == 0 and meta.st_nlink == 1
            and meta.st_mode == stat.S_IFREG | 0o444 and meta.st_size < 90)
    match = re.fullmatch(rb"([1-9][0-9]{6,8}) ([a-f0-9]{64})\n", path.read_bytes())
    require(match and transfer.MIN_SIZE <= int(match[1]) <= transfer.MAX_SIZE)
    return int(match[1]), match[2].decode("ascii")


def fresh():
    require(RUN.resolve(strict=True) == RUN and RUN.stat().st_uid == 0 and stat.S_IMODE(RUN.stat().st_mode) == 0o700)
    for item in (RUN / "compact-setup", RUN / "seat-started", Path("/run/user/1000")):
        require(not os.path.lexists(item))
    # Never hide an existing mount or a file modified since switch_root.
    require(not os.path.lexists(RUN / "upper/usr"))
    for row in Path("/proc/self/mounts").read_text().splitlines():
        path = row.split()[1]
        require(path != "/usr" and not path.startswith("/usr/"))


def ready(mode):
    # ncm.py runs under Type=exec and may take 15 seconds to configure.
    deadline = time.monotonic() + (18 if mode == "akita" else 2)
    while True:
        try:
            return link.check(mode)
        except ValueError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(.2)


def offered(conn, deadline):
    # macOS verifies the USB interface once more after TCP connects. If
    # it changes or disappears the host closes without writing a header.
    # Poll only readiness here. The unprivileged child reads every byte.
    poller = select.poll()
    poller.register(conn, select.POLLIN | select.POLLRDHUP)
    timeout = max(0, deadline - time.monotonic())
    events = poller.poll(int(timeout * 1000))
    return len(events) == 1 and events[0][1] == select.POLLIN


def listen(mode, device, address):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, device.encode("ascii") + b"\0")
        listener.bind((address, PORT))
        listener.listen(1)
        print("akita-desk: LISTEN", flush=True)
        deadline = time.monotonic() + 40
        while True:
            remaining = deadline - time.monotonic() if mode == "akita" else 18
            require(remaining > 0)
            listener.settimeout(remaining)
            conn, peer = listener.accept()
            try:
                require(conn.getsockname() == (address, PORT) and link.allowed(mode, address, peer[0]))
                if mode == "akita" and not offered(conn, deadline):
                    conn.close()
                    continue
                require(link.check(mode) == (device, address))
                conn.setblocking(True)
                return conn
            except BaseException:
                conn.close()
                raise


def ingest(conn, stream, size, digest):
    """Only the unprivileged child reads from the peer. The parent keeps the mount authority."""
    pid = os.fork()
    if pid == 0:
        try:
            os.setgroups([])
            os.setresgid(65534, 65534, 65534)
            os.setresuid(65534, 65534, 65534)
            require(os.getresuid() == (65534,) * 3 and os.getresgid() == (65534,) * 3 and not os.getgroups())
            resource.setrlimit(resource.RLIMIT_FSIZE, (size, size))
            transfer.receive(conn, stream, size, digest, timeout=165, acknowledge=False)
        except BaseException:
            os._exit(1)
        os._exit(0)
    child, status = os.waitpid(pid, 0)
    require(child == pid and os.waitstatus_to_exitcode(status) == 0)
    meta = os.fstat(stream.fileno())
    require(meta.st_size == size and meta.st_nlink == 1 and meta.st_uid == 0 and stat.S_ISREG(meta.st_mode))
    stream.seek(0)
    require(hashlib.file_digest(stream, "sha256").hexdigest() == digest)
    os.fchmod(stream.fileno(), 0o400)


def command(*argv):
    subprocess.run(argv, cwd="/", check=True, timeout=8, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL, env={"PATH": "/usr/bin", "LC_ALL": "C"})


def mount(target, source, kind, options):
    command("/usr/bin/mount", "-i", "-t", kind, "-o", options, source, target)


def mounted(path, kind, *options):
    row, = [line.split() for line in Path("/proc/self/mounts").read_text().splitlines()
            if line.split()[1] == str(path)]
    require(row[2] == kind and set(options) <= set(row[3].split(",")))


def home_file(undo, path, data):
    with (HOME / path).open("xb") as f:
        undo.callback((HOME / path).unlink)
        f.write(data)
        os.fchmod(f.fileno(), 0o600)
        os.fchown(f.fileno(), 1000, 1000)


def samples():
    with ExitStack() as undo:
        prepare_home(undo)
        undo.pop_all()


def prepare_home(undo):
    # Set up XDG folders only on a fresh, still-locked account. The app
    # session has no automatic xdg-user-dirs service. Music needs an
    # explicit XDG_MUSIC_DIR to discover the optional offline sample.
    require(HOME.resolve(strict=True) == HOME and HOME.stat().st_uid == 1000)
    folders = ("Desktop", "Documents", "Downloads", "Music", "Pictures", "Videos", "Public", "Templates")
    for folder in (*folders, ".config"):
        path = HOME / folder
        if not os.path.lexists(path):
            path.mkdir(mode=0o700)
            undo.callback(path.rmdir)
            os.chown(path, 1000, 1000)
        require(path.resolve(strict=True) == path and path.is_dir() and path.stat().st_uid == 1000)
    aliases = {"Downloads": "DOWNLOAD", "Public": "PUBLICSHARE"}
    dirs = "".join(f'XDG_{aliases.get(name, name.upper())}_DIR="$HOME/{name}"\n' for name in folders)
    home_file(undo, ".config/user-dirs.dirs", dirs.encode("ascii"))
    defaults = {"text/html": "Epiphany", "x-scheme-handler/http": "Epiphany",
                "x-scheme-handler/https": "Epiphany", "image/png": "Loupe", "audio/flac": "Music"}
    associations = "".join(f"{kind}=org.gnome.{app}.desktop;\n" for kind, app in defaults.items())
    home_file(undo, ".config/mimeapps.list", ("[Default Applications]\n" + associations
                                            + "video/webm=com.github.rafostar.Clapper.desktop;\n").encode("ascii"))
    if not (LAYER / "samples").exists():
        return
    for name in ASSETS:
        src = LAYER / "samples" / name
        require(src.resolve(strict=True) == src and src.is_file() and src.stat().st_size <= 8 << 20)
        home_file(undo, name, src.read_bytes())


class RollbackError(RuntimeError):
    pass


def activate(conn, mode, device, address, size, digest):
    mounts = []
    WORK.mkdir(mode=0o700)
    try:
        mount(WORK, "tmpfs", "tmpfs", f"size={size + (4 << 20)},mode=0700,nodev,nosuid,noexec")
        mounts.append(WORK)
        mounted(WORK, "tmpfs", "rw", "nodev", "nosuid", "noexec")
        with IMAGE.open("x+b", buffering=0) as f:
            ingest(conn, f, size, digest)
        require(link.check(mode) == (device, address))
        fresh()
        LAYER.mkdir(mode=0o700)
        mount(LAYER, IMAGE, "squashfs", "ro,nodev,nosuid,loop")
        mounts.append(LAYER)
        mounted(LAYER, "squashfs", "ro", "nodev", "nosuid")
        require((LAYER / "format").read_bytes() == b"akita-apps-1\n")
        # Only /usr is extended. The embedded files take priority on every
        # path. Keep the original root, /etc, /home and the PIN flow.
        lower = f"lowerdir={RUN}/lower/usr:{LAYER}/usr"
        mount(USR, "overlay", "overlay", f"ro,nodev,{lower}")
        mounts.append(USR)
        mounted(USR, "overlay", "ro", "nodev", lower)
        for name in ("bin/epiphany", "bin/kgx", "bin/nautilus", "bin/gnome-calculator", "local/bin/mm-chat"):
            require(os.access(USR / name, os.X_OK))
        samples()
    except BaseException:
        failed = False
        for path in reversed(mounts):
            try:
                # The helper itself can hold a reference to the new /usr.
                # Detach it now, then let the kernel reclaim the backing
                # mounts once the last pre-login descriptors have closed.
                command("/usr/bin/umount", "-i", "-l", path)
            except (OSError, subprocess.SubprocessError):
                failed = True
        if failed:
            raise RollbackError() from None
        try:
            WORK.rmdir()
        except OSError:
            # Never recurse into a nonempty directory during cleanup.
            pass
        raise


def main():
    os.umask(0o077)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    phase = "BOOT"
    try:
        require(len(sys.argv) == 1 and os.getuid() == os.geteuid() == 0
                and HERE == Path("/usr/local/lib/akita/compact/desk"))
        mode = Path("/etc/akita-compact-mode").read_text("ascii").strip()
        size, digest = spec(HERE / "apps.spec")
        fresh()
        phase = "LINK"
        device, address = ready(mode)
        phase = "OFFER"
        with listen(mode, device, address) as conn:
            phase = "LOAD"
            activate(conn, mode, device, address, size, digest)
            print("akita-desk: APPS_READY", flush=True)
            try:
                transfer.receipt(conn)
            except transfer.TransferError:
                print("akita-desk: RECEIPT_LOST", flush=True)
    except RollbackError:
        print("akita-desk: ROLLBACK_FAILED", flush=True)
        return 1
    except Exception:
        print(f"akita-desk: COMPACT_ONLY {phase}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
