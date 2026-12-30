#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Build the private peer lab runtime offline on Debian 13 ARM64.

Run as an ordinary user with busybox-static, Python 3.13 (including stdlib),
openssl, util-linux, iproute2, kmod and the running kernel's image and modules.
Supply trusted static ARM64 builds of the voice fixture and iroh-relay 1.7.0,
with independently recorded SHA-256 hashes. Neither executable is run here.
The Mac runner adds PID 1 and the current test scripts at boot.
"""

import argparse
from contextlib import ExitStack
import hashlib
import importlib.util
import os
from pathlib import Path
import stat
import subprocess
import sys


REPO = Path(__file__).resolve().parents[5]
spec = importlib.util.spec_from_file_location("headset_build", REPO / "audio/headset-lab/build.py")
headset = importlib.util.module_from_spec(spec)
spec.loader.exec_module(headset)
base = headset.base
MIB = base.MIB
require = base.require

DIRS = {"dev", "proc", "sys", "run", "tmp", "root", "home", "home/lab", "modules", "opt", "var", "sbin"}
PROGRAMS = ("usr/bin/python3.13", "usr/bin/openssl", "usr/bin/unshare", "usr/bin/setpriv", "usr/sbin/ip")
BIN_DIRS = ("usr/bin", "usr/sbin", "bin", "sbin")
LIB_DIRS = ("usr/lib/" + base.MULTIARCH, "lib/" + base.MULTIARCH)
PYTHON = "usr/lib/python3.13"
EXTENSIONS = {
    "_asyncio", "_bisect", "_blake2", "_bz2", "_contextvars", "_csv", "_datetime", "_decimal",
    "_hashlib", "_json", "_lzma", "_md5", "_multiprocessing", "_opcode", "_pickle", "_posixsubprocess",
    "_queue", "_random", "_sha1", "_sha2", "_sha3", "_socket", "_ssl", "_struct", "_typing", "_uuid",
    "array", "binascii", "fcntl", "math", "resource", "select", "termios", "unicodedata", "zlib",
}
REQUIRED_PYTHON = {"encodings/__init__.py", "http/client.py", "http/server.py", "ssl.py", "socket.py",
                   "subprocess.py", "concurrent/futures/thread.py"}
# The test passes subjects and extensions explicitly. No system CA files,
# personal OpenSSL settings, host account databases or private keys are copied.
OPENSSL = b"[req]\ndistinguished_name = subject\n[subject]\ncommonName = Common Name\n"
CONFIG = {
    "etc/ssl/openssl.cnf": OPENSSL,
    "usr/lib/ssl/openssl.cnf": OPENSSL,
    "etc/hosts": b"127.0.0.1 localhost\n::1 localhost\n",
    "etc/protocols": b"tcp 6 TCP\nudp 17 UDP\n",
    "etc/passwd": b"root:!:0:0:root:/root:/bin/sh\nlab:!:1000:1000:lab:/home/lab:/bin/sh\n",
    "etc/group": b"root:!:0:\nlab:!:1000:\n",
}


def python_files():
    """Use only the two Debian stdlib inventories and approved extension names."""
    listing = subprocess.run(
        ["/usr/bin/dpkg-query", "-L", "libpython3.13-minimal", "libpython3.13-stdlib"],
        cwd="/", env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"}, check=True, timeout=20,
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
    ).stdout
    require(0 < len(listing) <= 2 * MIB)
    required = REQUIRED_PYTHON.copy()
    for name in sorted(set(listing.decode("ascii").splitlines())):
        if not name.startswith("/" + PYTHON + "/"):
            continue
        rel = name[len(PYTHON) + 2:]
        path = Path(rel)
        require(rel and str(path) == rel and not path.is_absolute() and ".." not in path.parts)
        if set(path.parts) & {"test", "tests", "site-packages", "dist-packages", "__pycache__"}:
            continue
        if path.suffix == ".so":
            if str(path.parent) != "lib-dynload" or path.name.partition(".")[0] not in EXTENSIONS:
                continue
        elif path.suffix != ".py" or path.name in ("sitecustomize.py", "usercustomize.py"):
            continue
        source = base.SYSTEM / PYTHON / path
        if source.is_symlink():
            continue
        if path.name == "__init__.py" and source.stat().st_size == 0:
            # newc requires a nonempty payload. An empty package marker
            # and a single newline have the same import behavior.
            info = source.lstat()
            require(source.resolve(strict=True) == source and stat.S_ISREG(info.st_mode)
                    and info.st_uid in (0, os.geteuid()) and not info.st_mode & 0o6022)
            data = b"\n"
        else:
            data = base.read(source, 4 * MIB)
        required.discard(rel)
        yield name[1:], 0o644, data
    require(not required)


def runtime(release):
    for name, data in CONFIG.items():
        yield name, 0o644, data
    yield "etc/peer-release", 0o644, (release + "\n").encode("ascii")
    yield from base.module_plan(release, ("virtio_rng",), ())
    system = (base.SYSTEM,)
    busy = base.read(base.deb_path(system, BIN_DIRS, "busybox"), 8 * MIB, executable=True)
    base.needed(busy, program=True, static=True)
    yield "bin/busybox", 0o755, busy
    queue = [base.LOADER]
    for name in PROGRAMS:
        binary = base.deb_path(system, BIN_DIRS, Path(name).name)
        data = base.read(binary, 16 * MIB, executable=True)
        queue.extend(base.needed(data, program=True))
        yield name, 0o755, data
    for name, mode, data in python_files():
        if name.endswith(".so"):
            queue.extend(base.needed(data))
        yield name, mode, data
    seen = set()
    while queue:
        name = queue.pop()
        if name in seen:
            continue
        seen.add(name)
        require(len(seen) <= 128)
        path = base.deb_path(system, LIB_DIRS, name)
        data = base.read(path, 32 * MIB, executable=name == base.LOADER)
        queue.extend(base.needed(data))
        yield "lib/" + name, 0o755 if name == base.LOADER else 0o644, data


def build(args):
    release = base.builder_release()
    base.check_paths(args.helper, args.output, base.SYSTEM)
    helper = headset.checked_binary(args.helper, args.helper_sha256, static=True)
    relay = headset.checked_binary(args.relay, args.relay_sha256, static=True)
    # Secondary mix-up checks only. Trust comes from the supplied digests.
    require(all(marker in helper for marker in (b"MM_PEER_LAB", b"test-root.der", b"https://127.0.0.1:33443/",
                                               b"voice_frame", b"--voice-version")))
    require(all(marker in relay for marker in (b"iroh-relay", b"config-path", b"1.7.0")))
    require(helper != relay)
    image = base.read(base.SYSTEM / "boot" / ("vmlinuz-" + release), 64 * MIB)
    require(image[56:60] == b"ARM\x64" and b"Linux version " + release.encode("ascii") + b" " in image)
    files = [("bin/mm-chat-peer-lab", 0o755, helper), ("bin/iroh-relay", 0o755, relay)]
    size = len(helper) + len(relay)
    for record in runtime(release):
        size += len(record[2])
        require(size <= 126 * MIB)
        files.append(record)
    directories = DIRS.copy()
    for name, _, _ in files:
        directories.update(str(p) for p in Path(name).parents if str(p) != ".")

    out = args.output
    with ExitStack() as cleanup:
        out.mkdir(mode=0o700)
        cleanup.callback(out.rmdir)
        out.chmod(0o700)

        def create(name):
            path = out / name
            stream = open(path, "xb", opener=lambda p, flags: os.open(p, flags, 0o600))
            cleanup.callback(path.unlink)
            return stream

        with create("Image") as stream:
            stream.write(image)
        with create("runtime.cpio") as stream:
            base.newc(stream, files, directories=tuple(sorted(directories)))
            require(stream.tell() <= 127 * MIB)  # Reserve space for the runner's overlay.
        sums = []
        for name in ("Image", "runtime.cpio"):
            with (out / name).open("rb") as stream:
                sums.append(f"{hashlib.file_digest(stream, 'sha256').hexdigest()}  {name}\n")
        with create("SHA256SUMS") as stream:
            stream.write("".join(sums).encode("ascii"))
        cleanup.pop_all()


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError("Invalid peer lab builder arguments")


def main(argv=None):
    parser = Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("output", type=Path)
    for name in ("helper", "relay"):
        parser.add_argument("--" + name, type=Path, required=True)
        parser.add_argument("--" + name + "-sha256", required=True)
    previous = os.umask(0o077)
    try:
        build(parser.parse_args(argv))
    except (OSError, ValueError, base.lzma.LZMAError, subprocess.SubprocessError, KeyboardInterrupt):
        print("Could not build the peer lab runtime. Check paths, hashes and system packages.", file=sys.stderr)
        return 1
    finally:
        os.umask(previous)
    print("Built the offline peer lab runtime. No modules or services were started.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
