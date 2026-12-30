#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Build a private, disposable ARM64 headset test archive on Debian 13."""
import argparse
import hashlib
import importlib.util
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
spec = importlib.util.spec_from_file_location("wlab_build", REPO / "native/compact/wlan/sim/build.py")
base = importlib.util.module_from_spec(spec)
spec.loader.exec_module(base)
MIB = base.MIB
require = base.require
SYSTEM = Path("/")
LIB = "usr/lib/aarch64-linux-gnu"
MODULES = ("virtio_rng", "cmac", "ccm", "gcm", "ghash_generic", "ecdh_generic",
           "algif_hash", "algif_skcipher", "hci_uart", "rfcomm")
DIRS = ("dev", "proc", "sys", "tmp", "run", "root", "etc", "bin", "lib", "opt", "modules",
        "var", "var/lib", "var/lib/bluetooth", "usr", "usr/bin", "usr/lib")


def checked_binary(path, digest, *, static=False):
    require(re.fullmatch(r"[a-f0-9]{64}", digest))
    data = base.read(path, 32 * MIB, executable=True)
    require(hashlib.sha256(data).hexdigest() == digest)
    base.needed(data, program=True, static=static)
    return data


def python_sources():
    # Only files in these distribution packages, never a home directory,
    # sitecustomize, .pth hooks, virtual environment or pip installations.
    paths = subprocess.run(
        ["/usr/bin/dpkg-query", "-L", "libpython3.13-minimal", "libpython3.13-stdlib",
         "python3-dbus", "python3-gi"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
        cwd="/", env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"}, timeout=20, check=True,
    ).stdout.decode("ascii").splitlines()
    for name in sorted(set(paths)):
        if not name.startswith(("/usr/lib/python3.13/", "/usr/lib/python3/dist-packages/")):
            continue
        path = Path(name)
        if path.suffix not in (".py", ".so") or path.is_symlink():
            continue
        if path.name in ("sitecustomize.py", "usercustomize.py") or "test" in path.parts:
            continue
        if path.suffix == ".so" and "lib-dynload" in path.parts:
            if path.name.partition(".")[0] not in {
                "_asyncio", "_bz2", "_contextvars", "_ctypes", "_decimal", "_hashlib",
                "_json", "_lzma", "_multiprocessing", "_posixsubprocess", "_queue", "_random",
                "_sha2", "_socket", "_ssl",
                "_struct", "_uuid", "array", "binascii", "fcntl", "math", "resource",
                "select", "socket", "termios", "unicodedata", "zlib",
            }:
                continue
        yield name.lstrip("/"), path


def records(tools, btvirt, chat, release):
    busy = base.read(Path("/usr/bin/busybox"), 4 * MIB, executable=True)
    base.needed(busy, static=True, program=True)
    yield "bin/busybox", 0o755, busy
    yield "bin/mm-chat", 0o755, chat
    yield "bin/btvirt", 0o755, btvirt
    yield "etc/hfp-release", 0o644, (release + "\n").encode("ascii")
    yield from base.module_plan(release, MODULES, ("bluetooth", "hci_uart", "rfcomm"))
    programs = {
        "usr/bin/python3.13": Path("/usr/bin/python3.13"),
        "bin/dbus-daemon": Path("/usr/bin/dbus-daemon"),
        "bin/bluetoothd": tools / "usr/libexec/bluetooth/bluetoothd",
        "bin/btattach": tools / "usr/bin/btattach",
        "bin/bluealsa": tools / "usr/bin/bluealsa",
    }
    queue = [base.LOADER, "libgio-2.0.so.0", "libgobject-2.0.so.0", "libglib-2.0.so.0"]
    queue.extend(base.needed(btvirt, program=True))
    for name, path in programs.items():
        data = base.read(path, 16 * MIB, executable=True)
        queue.extend(base.needed(data, program=True))
        yield name, 0o755, data
    for name, path in python_sources():
        # The archive writer rejects empty records. Preserve empty Python
        # package markers without reading or copying any additional content.
        data = b"\n" if path.name == "__init__.py" and path.stat().st_size == 0 else base.read(path, 4 * MIB)
        if path.suffix == ".so":
            queue.extend(base.needed(data))
        yield name, 0o644, data
    for name in ("GIRepository", "GModule", "GObject", "GLib", "Gio"):
        target = f"{LIB}/girepository-1.0/{name}-2.0.typelib"
        yield target, 0o644, base.read(SYSTEM / target, 4 * MIB)
    seen = set()
    while queue:
        name = queue.pop()
        if name in seen:
            continue
        seen.add(name)
        path = base.deb_path((tools, SYSTEM), (LIB, "lib/aarch64-linux-gnu"), name)
        data = base.read(path, 32 * MIB)
        queue.extend(base.needed(data))
        yield "lib/" + name, 0o755 if name == base.LOADER else 0o644, data


def build(args):
    release = base.builder_release()
    base.check_paths(args.btvirt, args.output, args.tools)
    require(args.tools != SYSTEM and args.tools not in args.output.parents)
    chat = checked_binary(args.helper, args.helper_sha256, static=True)
    virt = checked_binary(args.btvirt, args.btvirt_sha256)
    image = base.read(SYSTEM / "boot" / ("vmlinuz-" + release), 64 * MIB)
    require(image[56:60] == b"ARM\x64" and b"Linux version " + release.encode("ascii") + b" " in image)
    files = list(records(args.tools, virt, chat, release))
    directories = set(DIRS)
    for name, _, _ in files:
        directories.update(str(parent) for parent in Path(name).parents if str(parent) != ".")
    with tempfile.TemporaryDirectory(dir=args.output.parent) as staging:
        tmp = Path(staging)
        with (tmp / "runtime.cpio").open("xb") as stream:
            base.newc(stream, files, directories=tuple(sorted(directories)))
        (tmp / "Image").write_bytes(image)
        sums = []
        for name in ("Image", "runtime.cpio"):
            with (tmp / name).open("rb") as stream:
                sums.append(f"{hashlib.file_digest(stream, 'sha256').hexdigest()}  {name}\n")
        (tmp / "SHA256SUMS").write_text("".join(sums), encoding="ascii")
        args.output.mkdir(mode=0o700)
        try:
            for path in tmp.iterdir():
                path.chmod(0o600)
                os.link(path, args.output / path.name)
        except BaseException:
            shutil.rmtree(args.output)
            raise


class Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, "Invalid headset builder arguments.\n")


def main():
    parser = Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("output", type=Path)
    for name in ("tools", "helper", "btvirt"):
        parser.add_argument("--" + name, required=True, type=Path)
        if name != "tools":
            parser.add_argument("--" + name + "-sha256", required=True)
    args = parser.parse_args()
    os.umask(0o077)
    try:
        build(args)
    except (OSError, ValueError, base.lzma.LZMAError, subprocess.SubprocessError, KeyboardInterrupt):
        sys.exit("Could not build the private Bluetooth test archive. Check paths, hashes and dependencies.")
    print("Built an offline QEMU runtime. No modules or services were started.")


if __name__ == "__main__":
    main()
