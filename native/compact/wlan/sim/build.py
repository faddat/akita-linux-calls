#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Assemble an owner-only wireless simulation bundle offline on Debian 13 arm64.

Use a trusted private compact Wi-Fi SquashFS and its independently recorded hash.
Supply installed Debian tools or pass --tools pointing to a trusted dpkg-deb -x
tree containing hostapd, dnsmasq-base, iw and any dependencies missing locally.
All inputs must be quiescent. No extracted program or kernel module is executed.
"""
import argparse
from contextlib import ExitStack
from hashlib import sha256
import lzma
import os
from pathlib import Path
import platform
import re
import stat
import struct
import subprocess
import sys


HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
SYSTEM = Path("/")
MULTIARCH = "aarch64-linux-gnu"
LOADER = "ld-linux-aarch64.so.1"
PROGRAMS = ("iw", "dnsmasq", "hostapd")
MODULES = ("loop", "overlay", "squashfs", "mac80211_hwsim", "virtio_rng",
           "ccm", "cmac", "gcm", "ghash_generic")
UNITS = ("wlab.target", "wlab.service", "wlab-seat.service", "wlab-supplicant.service", "wlab-nm.service")
GUEST = ("config.py", "seat.py", "lab.py", "conversation.py", "peer.py")
DIRS = ("bin", "dev", "proc", "sys", "run", "newroot", "modules", "etc", "opt",
        "opt/wlab", "opt/wlab/bin", "opt/wlab/lib", "units")
SONAME = re.compile(r"[A-Za-z0-9_+.-]+\.so(?:\.[A-Za-z0-9_+.-]+)?")
MIB = 1 << 20


def require(condition):
    if not condition:
        raise ValueError("Unexpected simulation build input")


def read(path, limit, *, executable=False):
    require(path.is_absolute() and path.resolve(strict=True) == path)
    with open(path, "rb", opener=lambda p, flags: os.open(p, flags | os.O_NOFOLLOW | os.O_NONBLOCK)) as src:
        meta = os.fstat(src.fileno())
        require(stat.S_ISREG(meta.st_mode) and meta.st_uid in (0, os.geteuid())
                and not meta.st_mode & 0o6022 and 0 < meta.st_size <= limit
                and (not executable or meta.st_mode & 0o100))
        data = src.read(meta.st_size + 1)
        require(len(data) == meta.st_size)
        return data


def builder_release():
    kernel = os.uname()
    distro = platform.freedesktop_os_release()
    require(os.getuid() == os.geteuid() != 0 and kernel.sysname == "Linux" and kernel.machine == "aarch64"
            and distro.get("ID") == "debian" and distro.get("VERSION_ID") == "13"
            and re.fullmatch(r"[0-9][0-9A-Za-z.+_~-]{0,127}", kernel.release))
    return kernel.release


def check_paths(root, out, tools):
    require(root.is_absolute() and out.is_absolute() and out.name and ".." not in out.parts
            and out.parent.resolve(strict=True) == out.parent and not os.path.lexists(out)
            and REPO not in out.parents)
    parent = out.parent.stat()
    require(out.parent.is_dir() and parent.st_uid == os.geteuid() and stat.S_IMODE(parent.st_mode) == 0o700)
    if tools != SYSTEM:
        require(tools.is_absolute() and tools.resolve(strict=True) == tools and tools.is_dir()
                and tools not in out.parents and not tools.stat().st_mode & 0o022)


def needed(data, *, static=False, program=False):
    """Read ELF64 program headers and DT_NEEDED without invoking ldd or a loader."""
    require(len(data) >= 64 and data[:7] == b"\x7fELF\x02\x01\x01")
    kind, machine, version, entry, offset = struct.unpack_from("<HHIQQ", data, 16)
    header, stride, count = struct.unpack_from("<HHH", data, 52)
    require(kind in (2, 3) and (machine, version, header, stride) == (183, 1, 64, 56)
            and offset >= header and 1 <= count <= 256 and offset + count * stride <= len(data))
    loads, dynamic, interpreter = [], [], []
    for n in range(count):
        tag, flags, pos, addr, _, size, mem, _ = struct.unpack_from("<IIQQQQQQ", data, offset + n*stride)
        require(pos + size <= len(data))
        if tag == 1:  # PT_LOAD
            require(size <= mem)
            loads.append((addr, pos, size, flags))
        elif tag == 2:  # PT_DYNAMIC
            require(not dynamic and 0 < size <= MIB and size % 16 == 0)
            for key, value in struct.iter_unpack("<QQ", data[pos:pos+size]):
                if key == 0:
                    break
                dynamic.append((key, value))
            else:
                require(False)
        elif tag == 3:  # PT_INTERP
            interpreter.append(data[pos:pos+size])
    require(any(flags & 1 and (not program or addr <= entry < addr + size)
                for addr, _, size, flags in loads))
    names = [value for key, value in dynamic if key == 1]
    if static:
        require(not interpreter and not names)
        return []
    if program:
        require(interpreter == [b"/lib/ld-linux-aarch64.so.1\0"] and names)
    require(dynamic)
    if not names:
        return []
    # DT_STRTAB is a virtual address. Locate its entire file-backed mapping.
    address, = [value for key, value in dynamic if key == 5]
    length, = [value for key, value in dynamic if key == 10]
    start, = [pos + address - addr for addr, pos, size, _ in loads
              if addr <= address < address + length <= addr + size]
    result = []
    for off in names:
        require(off < length)
        end = data.index(b"\0", start + off, start + length)
        name = data[start+off:end].decode("ascii")
        require(SONAME.fullmatch(name) and len(name) <= 160)
        result.append(name)
    return result


def deb_path(bases, folders, name):
    """Resolve Debian usrmerge and local SONAME links only within the chosen tree."""
    for base in bases:
        allowed = {base / directory for directory in folders}
        for directory in folders:
            candidate = base / directory / name
            if os.path.lexists(candidate):
                real = candidate.resolve(strict=True)
                require(real.parent in allowed)
                return real
    raise ValueError("Missing Debian dependency")


def runtime(tools):
    busy = read(deb_path((SYSTEM,), ("usr/bin", "bin"), "busybox"), 8*MIB, executable=True)
    needed(busy, static=True, program=True)
    yield "bin/busybox", 0o755, busy
    yield "opt/wlab/bin/busybox", 0o755, busy
    queue = [LOADER]
    for name in PROGRAMS:
        path = deb_path((tools,), ("usr/sbin", "usr/bin", "sbin", "bin"), name)
        binary = read(path, 16*MIB, executable=True)
        queue.extend(needed(binary, program=True))
        yield "opt/wlab/bin/" + name, 0o755, binary
    folders = ("usr/lib/" + MULTIARCH, "lib/" + MULTIARCH)
    seen = set()
    while queue:
        name = queue.pop(0)
        if name in seen:
            continue
        seen.add(name)
        require(len(seen) <= 128)
        path = deb_path((tools, SYSTEM), folders, name)
        data = read(path, 32*MIB, executable=name == LOADER)
        queue.extend(needed(data))
        yield "opt/wlab/lib/" + name, 0o755 if name == LOADER else 0o644, data


def module_bytes(path, release):
    data = read(path, 32*MIB)
    if path.suffix == ".xz":
        decoder = lzma.LZMADecompressor(format=lzma.FORMAT_XZ, memlimit=128*MIB)
        data = decoder.decompress(data, max_length=32*MIB)
        require(decoder.eof and not decoder.unused_data)
    require(data[:7] == b"\x7fELF\x02\x01\x01" and data[16:20] == b"\x01\x00\xb7\x00"
            and b"vermagic=" + release.encode("ascii") + b" " in data)
    return data


def modules(release):
    # The guest checks for no radios before loading this exact module with radios=2.
    yield from module_plan(release, MODULES, ("mac80211_hwsim",))


def module_plan(release, requested, required_files):
    # --show-depends only lists the dependency plan. Never pass that plan to a shell.
    directories = (SYSTEM / "lib/modules" / release, SYSTEM / "usr/lib/modules" / release)
    base = directories[0].resolve(strict=True)
    require(base in directories and base.is_dir())
    seen = {}
    for request in requested:
        report = subprocess.run(
            ["/usr/sbin/modprobe", "--show-depends", "--ignore-install", "--set-version", release, request],
            cwd="/", env={"LC_ALL": "C", "PATH": "/usr/sbin:/usr/bin:/sbin:/bin"},
            check=True, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            timeout=15).stdout
        require(0 < len(report) <= MIB)
        found = False
        for line in report.decode("ascii").splitlines():
            action, arg = line.split()
            if action == "builtin":
                require(re.fullmatch(r"[A-Za-z0-9_-]+", arg))
                found |= arg.replace("-", "_") == request
                continue
            path = Path(arg)
            require(action == "insmod" and ".." not in path.parts and set(directories).intersection(path.parents))
            real = path.resolve(strict=True)
            require(base in real.parents and real.name == path.name
                    and re.fullmatch(r"[A-Za-z0-9_-]+\.ko(?:\.xz)?", real.name))
            name = real.name.removesuffix(".xz")
            key = name.removesuffix(".ko").replace("-", "_")
            found |= key == request
            if key in seen:
                require(seen[key] == real)
                continue
            seen[key] = real
            require(len(seen) <= 99)
            yield f"modules/{len(seen):02d}-{name}", 0o644, module_bytes(real, release)
        require(found)
    require(all(name in seen for name in required_files))


def records(root_data, digest, release, tools):
    yield "init", 0o755, read(HERE / "init", MIB)
    yield "root.sqfs", 0o600, root_data
    yield "etc/wlab-kernel.release", 0o644, (release + "\n").encode("ascii")
    yield "etc/wlab-root.sha256", 0o644, (digest + "  /run/demo/root.sqfs\n").encode("ascii")
    for name in UNITS:
        yield "units/" + name, 0o644, read(HERE / "units" / name, MIB)
    for name in GUEST:
        yield "opt/wlab/" + name, 0o644, read(HERE / "guest" / name, MIB)
    yield from runtime(tools)
    yield from modules(release)


def newc(stream, files, *, directories=DIRS):
    """Emit reproducible, single-link root-owned records and a padded trailer."""
    names = set()

    def add(name, mode, data=b""):
        require(name != "." and not Path(name).is_absolute() and str(Path(name)) == name
                and name not in names and (str(Path(name).parent) in directories or "/" not in name)
                and re.fullmatch(r"[A-Za-z0-9_+.@/-]+", name) and ".." not in Path(name).parts)
        names.add(name)
        raw = name.encode("ascii") + b"\0"
        fields = (len(names), mode, 0, 0, 1, 0, len(data), 0, 0, 0, 0, len(raw), 0)
        stream.write(b"070701" + b"".join(f"{value:08x}".encode("ascii") for value in fields))
        stream.write(raw)
        stream.write(bytes(-stream.tell() % 4))
        stream.write(data)
        stream.write(bytes(-stream.tell() % 4))
        require(stream.tell() <= 128*MIB)

    for directory in directories:
        add(directory, stat.S_IFDIR | 0o755)
    for name, permissions, data in files:
        require(data and permissions in (0o600, 0o644, 0o755))
        add(name, stat.S_IFREG | permissions, data)
    raw = b"TRAILER!!!\0"
    fields = (len(names)+1, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0, len(raw), 0)
    stream.write(b"070701" + b"".join(f"{value:08x}".encode("ascii") for value in fields) + raw)
    stream.write(bytes(-stream.tell() % 512))
    require(stream.tell() <= 128*MIB)


def build(root, out, tools, digest):
    release = builder_release()
    check_paths(root, out, tools)
    require(re.fullmatch(r"[0-9a-f]{64}", digest))
    root_data = read(root, 120*MIB)
    require(len(root_data) > 4096 and root_data[:4] == b"hsqs" and sha256(root_data).hexdigest() == digest
            and struct.unpack_from("<HH", root_data, 28) == (4, 0)
            and 96 < struct.unpack_from("<Q", root_data, 40)[0] <= len(root_data))
    image = read(SYSTEM / "boot" / ("vmlinuz-" + release), 64*MIB)
    require(image[56:60] == b"ARM\x64" and b"Linux version " + release.encode("ascii") + b" " in image)
    with ExitStack() as rollback:
        out.mkdir(mode=0o700)
        rollback.callback(out.rmdir)
        out.chmod(0o700)

        def create(name):
            path = out / name
            stream = open(path, "xb", opener=lambda p, flags: os.open(p, flags, 0o600))
            rollback.callback(path.unlink)
            os.fchmod(stream.fileno(), 0o600)
            return stream

        with create("Image") as stream:
            stream.write(image)
        with create("lab.cpio") as stream:
            newc(stream, records(root_data, digest, release, tools))
        with (out / "lab.cpio").open("rb") as src:
            archive = sha256()
            for block in iter(lambda: src.read(MIB), b""):
                archive.update(block)
        with create("SHA256SUMS") as stream:
            stream.write((f"{sha256(image).hexdigest()}  Image\n"
                          f"{archive.hexdigest()}  lab.cpio\n").encode("ascii"))
        rollback.pop_all()


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError("Unexpected arguments")


def main(argv=None):
    parser = Parser(prog="build.py", description=__doc__, allow_abbrev=False)
    parser.add_argument("root_sqfs", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--tools", type=Path, default=SYSTEM)
    parser.add_argument("--root-sha256", required=True)
    try:
        args = parser.parse_args(argv)
        build(args.root_sqfs, args.out, args.tools, args.root_sha256)
    except (Exception, KeyboardInterrupt):
        print("Offline wireless simulation build refused.", file=sys.stderr)
        return 1
    print("Built a private offline wireless simulation bundle.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
