#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Pack an optional private Android 35 ART fixture for the offline Wi-Fi lab.

Use an unprivileged Debian 13 ARM64 account, an installed mksquashfs, and a
trusted, quiescent clean runtime. Supply independent APK and JAR SHA-256 pins.
Only the Android runtime and three checked app inputs enter the SquashFS.
"""
from contextlib import ExitStack
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
from io import BytesIO
import os
from pathlib import Path
import re
import stat
import struct
import subprocess
import sys
import tempfile
import zipfile


HERE = Path(__file__).resolve().parent
spec = spec_from_file_location("_wlab_build", HERE / "build.py")
base = module_from_spec(spec)
spec.loader.exec_module(base)
require, MIB = base.require, base.MIB
RUNNER = base.REPO / "iroh/chat/tests/art/run.py"
APP = "data/local/tmp/mm"
LIBRARY = "lib/arm64-v8a/libmobile_chat.so"
CLASS = b"Lorg/manjaro/mobile/chat/JavaPeer;"
EMPTY = ("dev", "proc", "run/wlab-peer", "sys", "odm", "product", "system_ext", "vendor",
         "mnt/expand", "data/dalvik-cache", APP + "/tmp", APP + "/lib")
APEX = {"apex/com.android." + part for part in (
    "art", "conscrypt", "i18n", "neuralnetworks", "os.statsd", "resolv", "runtime", "tethering", "tzdata")}
SYSTEM = {"system/" + part for part in ("bin", "etc", "framework", "lib64", "apex")}
LINKER = {"linkerconfig/" + part for part in (
    "ld.config.txt", "apex.libraries.config.txt", "com.android.art/ld.config.txt",
    "com.android.runtime/ld.config.txt")}
BINARIES = {"apex/com.android.runtime/bin/linkerconfig", "apex/com.android.runtime/bin/linker64",
            "apex/com.android.art/bin/dalvikvm64"}
BOOT = {"apex/com.android.art/javalib/" + jar + ".jar" for jar in (
    "core-oj", "core-libart", "okhttp", "bouncycastle", "apache-xml")} | {
        "apex/com.android.i18n/javalib/core-icu4j.jar", "apex/com.android.conscrypt/javalib/conscrypt.jar"}
TZ = "apex/com.android.tzdata/etc/tz/"
CONFIG = {
    "apex/apex-info-list.xml", "system/etc/linker.config.pb",
    "apex/com.android.runtime/etc/linker.config.pb", "apex/com.android.art/etc/linker.config.pb",
    "apex/com.android.i18n/etc/icu/icudt75l.dat",
    *(p + "/apex_manifest.pb" for p in APEX),
    *("system/etc/" + name + ".libraries.txt" for name in ("sanitizer", "public", "llndk")),
    TZ + "tzdata", TZ + "tz_version",
    *(TZ + "versioned/8/" + f for f in ("tzlookup.xml", "tzdata", "tz_version", "telephonylookup.xml")),
    *(TZ + "versioned/8/icu/" + name + ".res" for name in
      ("zoneinfo64", "windowsZones", "timezoneTypes", "metaZones")),
}
ALIASES = {"bin": "system/bin", "etc": "system/etc"}


def one_java_peer(dex):
    """Follow the sole class_def through type_ids to its actual descriptor."""
    require(112 <= len(dex) < 32768 and re.fullmatch(rb"dex\n0(?:35|37|38|39|40)\0", dex[:8])
            and struct.unpack_from("<III", dex, 32) == (len(dex), 112, 0x12345678))

    def table(pos, width):
        count, offset = struct.unpack_from("<II", dex, pos)
        require(count and offset >= 112 and offset % 4 == 0 and offset + count*width <= len(dex))
        return count, offset

    ns, strings = table(56, 4)
    nt, types = table(64, 4)
    nc, classes = table(96, 32)
    require(nc == 1 and strings + ns*4 <= types and types + nt*4 <= classes)
    type_idx, = struct.unpack_from("<I", dex, classes)
    require(type_idx < nt)
    string_idx, = struct.unpack_from("<I", dex, types + 4*type_idx)
    require(string_idx < ns)
    pos, = struct.unpack_from("<I", dex, strings + 4*string_idx)
    require(pos >= classes + 32 and dex.startswith(bytes([len(CLASS)]) + CLASS + b"\0", pos))


def member(archive, name, limit):
    info = archive.getinfo(name)
    require(0 < info.file_size < limit and not info.flag_bits & 1
            and info.compress_type in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED))
    content = archive.read(info)
    require(len(content) == info.file_size)
    return content


def inputs(root, apk_hash, jar_hash):
    app = root / APP
    files = {}
    for name, limit in (("app.apk", 64*MIB), ("art-peer.jar", MIB), ("lib/libmobile_chat.so", 64*MIB)):
        path = app / name
        meta = path.lstat()
        require(meta.st_uid == os.geteuid() and meta.st_nlink == 1 and meta.st_mode == 0o100400)
        files[name] = base.read(path, limit)
    for name, pin in (("app.apk", apk_hash), ("art-peer.jar", jar_hash)):
        require(re.fullmatch(r"[a-f0-9]{64}", pin) and sha256(files[name]).hexdigest() == pin)
    with zipfile.ZipFile(BytesIO(files["app.apk"])) as apk:
        names = apk.namelist()
        require(len(names) == len(set(names)) and {"AndroidManifest.xml", "classes.dex", LIBRARY} <= set(names))
        library = files["lib/libmobile_chat.so"]
        require(member(apk, LIBRARY, 64*MIB) == library and library[:7] == b"\x7fELF\x02\x01\x01"
                and library[16:20] == b"\x03\x00\xb7\x00")
    with zipfile.ZipFile(BytesIO(files["art-peer.jar"])) as jar:
        require(jar.namelist() == ["classes.dex"])
        one_java_peer(member(jar, "classes.dex", 32768))
    return files


def directory(path):
    path.mkdir(mode=0o755)
    path.chmod(0o755)


def write(path, data, mode):
    with path.open("xb") as stream:
        stream.write(data)
        os.fchmod(stream.fileno(), mode)


def allowed(name):
    if name in CONFIG | LINKER | BINARIES:
        return True
    path = Path(name)
    if path.suffix == ".so":
        return str(path.parent) in {"system/lib64", *(p + "/lib64" for p in APEX)} or (
            str(path.parent) == "apex/com.android.runtime/lib64/bionic")
    return path.suffix == ".jar" and str(path.parent) in {"system/framework", *(p + "/javalib" for p in APEX)}


def check_link(name, target):
    # Each '..' must precede the ordinary components and stay within the tree.
    # That also prevents a linked directory changing the meaning of '..'.
    parts = list(Path(name).parent.parts)
    require(re.fullmatch(r"[-a-zA-Z0-9_./+@]+", target) and not target.startswith("/"))
    descending = False
    for piece in target.split("/"):
        if piece == "..":
            require(parts and not descending)
            parts.pop()
        else:
            require(piece not in ("", "."))
            parts.append(piece)
            descending = True
    require(parts and parts[0] in ("apex", "system", "linkerconfig"))


def stage(root, tree, app_files):
    """Copy the selected runtime into a fresh private tree. Never follow source links."""
    directory(tree)
    device = root.stat().st_dev
    links, regular = {}, set()
    count = size = 0

    def visit(name):
        nonlocal count, size
        count += 1
        require(count <= 2048 and len(name) <= 256
                and all(re.fullmatch(r"[-a-zA-Z0-9_+@][-a-zA-Z0-9_.+@]*", part)
                        for part in Path(name).parts))
        src, dest = root / name, tree / name
        info = src.lstat()
        require(info.st_dev == device and info.st_uid in (0, os.geteuid()))
        if stat.S_ISLNK(info.st_mode):
            target = os.readlink(src)
            require(name not in BINARIES and (name not in ALIASES or target == ALIASES[name]))
            check_link(name, target)
            links[name] = target
            return
        require(name not in ALIASES and not info.st_mode & 0o6022)
        if stat.S_ISDIR(info.st_mode):
            directory(dest)
            for child in sorted(src.iterdir()):
                visit(name + "/" + child.name)
            return
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and allowed(name)
                and bool(info.st_mode & 0o111) == (name in BINARIES))
        size += info.st_size
        require(size <= 512*MIB)
        data = base.read(src, 64*MIB)
        if name.endswith((".xml", ".txt")):
            require(not any(marker in data for marker in (os.fsencode(root), b"/Users/", b"/home/")))
        write(dest, data, 0o755 if name in BINARIES else 0o644)
        regular.add(name)

    for branch in ("apex", "system", "linkerconfig"):
        parent = root / branch
        require(parent.resolve(strict=True) == parent and parent.is_dir()
                and parent.stat().st_dev == device and not parent.stat().st_mode & 0o022)
        directory(tree / branch)
    for name in sorted(APEX | SYSTEM | {"apex/apex-info-list.xml"} | set(ALIASES)):
        visit(name)
    for name in sorted(LINKER):
        parent = (tree / name).parent
        if parent != tree / "linkerconfig":
            require((root / name).parent.resolve(strict=True) == (root / name).parent)
            directory(parent)
        visit(name)
    # Validate every target inside the reconstructed selection before adding any data/.
    for name, target in links.items():
        (tree / name).symlink_to(target)
    for name in links:
        target = (tree / name).resolve(strict=True)
        require(tree in target.parents and (root / name).resolve(strict=True) == root / target.relative_to(tree))
    require(BINARIES <= regular and LINKER | BOOT | {
        "apex/apex-info-list.xml", "system/bin/linker64", "system/lib64/libc.so"} <= regular | links.keys())
    for relative in EMPTY:
        for path in (*reversed(Path(relative).parents), Path(relative)):
            if path != Path(".") and not (tree / path).exists():
                directory(tree / path)
    for name, content in app_files.items():
        write(tree / APP / name, content, 0o644)


def squash(work):
    target = work / "android.sqfs"
    subprocess.run(["/usr/bin/mksquashfs", "tree", "android.sqfs", "-noappend", "-no-xattrs",
                    "-no-exports", "-all-root", "-comp", "gzip", "-all-time", "0", "-mkfs-time", "0",
                    "-processors", "2", "-mem", "80M", "-no-progress", "-quiet"],
                   cwd=work, env={"LC_ALL": "C", "PATH": "/usr/bin:/bin"}, check=True, timeout=300,
                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    image = base.read(target, 128*MIB)
    require(image[:4] == b"hsqs" and struct.unpack_from("<HH", image, 28) == (4, 0)
            and 96 < struct.unpack_from("<Q", image, 40)[0] <= len(image))
    return image


def build(root, out, apk_hash, jar_hash):
    base.builder_release()
    base.check_paths(root, out, root)
    require(root.name and root.stat().st_uid == os.geteuid() and stat.S_IMODE(root.stat().st_mode) == 0o700)
    files = inputs(root, apk_hash, jar_hash)
    runner = base.read(RUNNER, MIB)
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        work = Path(tmp)
        stage(root, work / "tree", files)
        image = squash(work)
    record = f"{sha256(image).hexdigest()}  /run/demo/android.sqfs\n".encode("ascii")
    with ExitStack() as rollback:
        out.mkdir(mode=0o700)
        rollback.callback(out.rmdir)
        out.chmod(0o700)
        path = out / "android.cpio"
        with path.open("x+b") as stream:
            rollback.callback(path.unlink)
            os.fchmod(stream.fileno(), 0o600)
            base.newc(stream, [("android.sqfs", 0o600, image), ("etc/wlab-art.sha256", 0o644, record),
                               ("opt/wlab/art_test.py", 0o644, runner)])
            stream.seek(0)
            digest = sha256()
            for block in iter(lambda: stream.read(MIB), b""):
                digest.update(block)
        sums = out / "SHA256SUMS"
        with sums.open("xb") as stream:
            rollback.callback(sums.unlink)
            os.fchmod(stream.fileno(), 0o600)
            stream.write(f"{digest.hexdigest()}  android.cpio\n".encode("ascii"))
        rollback.pop_all()


def main(argv=None):
    parser = base.Parser(prog="build_art.py", description=__doc__, allow_abbrev=False)
    parser.add_argument("root", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--apk-sha256", required=True)
    parser.add_argument("--jar-sha256", required=True)
    try:
        args = parser.parse_args(argv)
        build(args.root, args.out, args.apk_sha256, args.jar_sha256)
    except (Exception, KeyboardInterrupt):
        print("Offline Android simulation build refused.", file=sys.stderr)
        return 1
    print("Built a private Android simulation add-on.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
