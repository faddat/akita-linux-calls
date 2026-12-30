#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Offline checks of the unsigned Akita v4 package and its actual embedded compact root."""
import argparse
import ast
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from typing import NamedTuple


if __name__ == "__main__":
    sys.dont_write_bytecode = True

HERE = Path(__file__).resolve().parent
NATIVE = HERE.parent
BOOT = NATIVE.parent / "boot"
HANDOFF = runpy.run_path(str(NATIVE / "test-handoff.py"))
COMPAT = runpy.run_path(str(BOOT / "compat/handoff.py"))
BUILD = runpy.run_path(str(BOOT / "build.py"))
CPIO = runpy.run_path(str(NATIVE / "board_check.py"))
SELECT = runpy.run_path(str(HERE / "select_root.py"))
STAGE = runpy.run_path(str(HERE / "stage.py"))
PAYLOAD = STAGE["PAYLOAD"]
RELEASE = SELECT["RELEASE"]
RAMDISK = "initramfs.cpio.lz4"
MAX_RAMDISK = 66_900_000
LINKS = "blockdev cat chmod cmp grep ip mkdir mount mv readlink sha256sum sleep stat switch_root uname".split()


class Refused(ValueError):
    """Only fixed, non-sensitive check descriptions appear on the console."""


def require(ok, reason):
    if not ok:
        raise Refused(reason)


@contextmanager
def checking(reason):
    try:
        yield
    except Refused:
        raise
    except Exception:
        raise Refused(reason) from None


def regular(path, limit):
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and 0 < info.st_size <= limit, "invalid reference or package file")
    return path


def package(work, board, source, unpacker):
    """Run the existing Akita audits against a private snapshot, never the source tree."""
    require(stat.S_ISDIR(source.lstat().st_mode), "invalid package directory")
    limits = {**BUILD["LIMITS"], "MANIFEST.json": 1 << 20}
    require({p.name for p in source.iterdir()} == set(limits), "unexpected unsigned package inventory")
    private = work / "package"
    private.mkdir(mode=0o700)
    for name, limit in limits.items():
        shutil.copyfile(regular(source / name, limit), private / name)
        if name.endswith(".img") and (private / name).stat().st_size >= 64:
            with (private / name).open("rb") as part:
                part.seek(-64, os.SEEK_END)
                require(part.read(4) != b"AVBf", "unexpected AVB footer")
    # The normal validator checks the MP overlay itself. Also reject a padded
    # signed partition or trailing data after the single page-aligned table.
    table = (private / "dtbo.img").read_bytes()
    _, total, _, _, _, _, _, _, size, offset = struct.unpack_from(">10I", table)
    require(offset == 64 and total == offset + size and len(table) == ((total+4095) & ~4095)
            and not any(table[total:]), "unexpected overlay extent")
    manifest = json.loads((private / "MANIFEST.json").read_bytes())
    refs = {"kernel": regular(board / "Image", 128 << 20),
            "dtb": regular(board / "zuma-akita.dtb", 2 << 20),
            "initramfs": regular(board / RAMDISK, MAX_RAMDISK)}
    for key, path in refs.items():
        record = manifest["inputs"][key]
        require(record["size"] == path.stat().st_size and record["sha256"] == BUILD["sha256"](path),
                "manifest and builder inputs differ")
    pinned = HANDOFF["pin_unpacker"](regular(unpacker, 1 << 20), work)
    HANDOFF["validate_package"](work, board, private, pinned, "akita", None, None)
    checked = HANDOFF["checked"]
    for name in ("boot", "vendor_kernel_boot"):
        checked(work, [sys.executable, "-IB", pinned, "--boot_img", private / (name + ".img"),
                       "--out", name], "unpack")
    image = work / "Image"
    with image.open("xb") as output:
        checked(work, ["lz4", "-dc", "boot/kernel"], "kernel decompression", stdout=output)
    embedded = work / "vendor_kernel_boot/vendor_ramdisk00"
    dtb = work / "vendor_kernel_boot/dtb"
    for name, actual in (("kernel", image), ("dtb", dtb), ("initramfs", embedded)):
        require(HANDOFF["same_contents"](actual, refs[name]), "unpacked bytes differ from the builder")
    require(b"Linux version " + RELEASE.encode() + b" " in image.read_bytes(), "wrong kernel release")
    checked(work, [sys.executable, "-IB", "-c",
                   "import runpy,sys; from pathlib import Path; "
                   "runpy.run_path(sys.argv[1])['check_akita_selector'](Path('vendor_kernel_boot/dtb'),"
                   "'dtc', Path('.'))", BOOT / "build.py"], "Akita DTB selector")
    return embedded


def elf(data, *, static=False):
    require(len(data) >= 4096 and data[:7] == b"\x7fELF\x02\x01\x01", "missing ARM64 executable")
    kind, machine, version, entry, offset = struct.unpack_from("<HHIQQ", data, 16)
    header, stride, count = struct.unpack_from("<HHH", data, 52)
    require(kind in (2, 3) and (machine, version, header, stride) == (183, 1, 64, 56)
            and offset >= header and 1 <= count <= 256 and offset + count*stride <= len(data),
            "invalid ARM64 program header")
    executable = False
    for n in range(count):
        tag, flags, pos, addr, _, length, mem, _ = struct.unpack_from("<IIQQQQQQ", data, offset+n*stride)
        require(pos + length <= len(data), "truncated ARM64 program")
        if tag == 1 and flags & 1 and addr <= entry < addr + length <= addr + mem:
            executable = True
        if static:
            require(tag != 3, "unexpected BusyBox interpreter")
            if tag == 2:
                require(length % 16 == 0 and all(k != 1 for k, _ in struct.iter_unpack(
                    "<QQ", data[pos:pos+length])), "unexpected BusyBox dependency")
    require(executable, "missing ARM64 entry point")


def newc(stream, root):
    """Accept just the compact build recipe. Never use an archive name as a host path."""
    reader = CPIO["_CpioReader"](stream)
    directory = stat.S_IFDIR | 0o755
    expected = {name: directory for name in (".", "bin", "dev", "etc", "newroot", "proc", "run", "sys")}
    expected.update({"bin/" + name: stat.S_IFLNK | 0o777 for name in LINKS})
    expected.update({name: stat.S_IFREG | mode for name, mode in (
        ("init", 0o755), ("bin/busybox", 0o755), ("etc/kernel.release", 0o600),
        ("etc/root.spec", 0o600), ("root.sqfs", 0o600))})
    files = {}
    while True:
        header = reader.exact(110, "header")
        require(re.fullmatch(rb"070701[0-9A-Fa-f]{104}", header), "invalid newc header")
        fields = [int(header[i:i+8], 16) for i in range(6, 110, 8)]
        _, mode, uid, gid, links, stamp, length, _, _, _, _, width, checksum = fields
        require(1 < width <= 128 and not (uid or gid or stamp or checksum or fields[9] or fields[10]),
                "invalid newc metadata")
        raw = reader.exact(width, "name")
        require(raw.endswith(b"\0") and not raw[:-1].count(b"\0"), "invalid newc name")
        name = raw[:-1].decode("ascii").removeprefix("./")
        reader.padding()
        if name == "TRAILER!!!":
            require(raw == b"TRAILER!!!\0" and not expected and not mode and not length and not any(reader.read(512))
                    and not stream.read(1), "invalid newc inventory or trailer")
            break
        require(expected.pop(name, None) == mode and (links >= 1 if mode == directory else links == 1),
                "unexpected, duplicate or unsafe newc entry")
        if name == "root.sqfs":
            require(4096 < length <= 120 << 20, "unexpected embedded root size")
            with root.open("xb") as output:
                while length:
                    block = reader.exact(min(1 << 20, length), "root")
                    output.write(block)
                    length -= len(block)
        else:
            require(length <= 8 << 20, "oversized initramfs component")
            data = reader.exact(length, "payload")
            if mode == directory:
                require(not data, "unexpected directory data")
            elif stat.S_ISLNK(mode):
                require(data == b"busybox", "unexpected BusyBox link")
            else:
                files[name] = data
        reader.padding()
    require(files["init"] == (HERE / "init").read_bytes(), "embedded init or its guards changed")
    require(files["etc/kernel.release"] == (RELEASE + "\n").encode(), "wrong initramfs release")
    elf(files["bin/busybox"], static=True)
    spec = f"{root.stat().st_size} {BUILD['sha256'](root)}\n".encode()
    require(files["etc/root.spec"] == spec, "embedded root length or SHA-256 mismatch")
    with root.open("rb") as source:
        require(source.read(4) == b"hsqs", "missing SquashFS header")


def ramdisk(work, image, board):
    COMPAT["legacy"](regular(image, MAX_RAMDISK).read_bytes(), "compact ramdisk")
    root = work / "root.sqfs"
    with tempfile.TemporaryFile(dir=work) as raw:
        HANDOFF["checked"](work, ["lz4", "-dc", image], "ramdisk decompression", stdout=raw)
        raw.seek(0)
        newc(raw, root)
    reference = board / "root.sqfs"
    if os.path.lexists(reference):
        require(HANDOFF["same_contents"](root, regular(reference, 120 << 20)), "builder root mismatch")
    return root


class Entry(NamedTuple):
    mode: str
    uid: int
    gid: int
    size: int
    target: str = ""


def listing(data):
    """Numeric unsquashfs -lln listing in the C locale. No host extraction."""
    entries = {}
    for line in data.decode("ascii").splitlines():
        match = re.fullmatch(r"([dl-][rwxstST-]{9})\s+(\d+)\s*/\s*(\d+)\s+(\d+)\s+\S+\s+\S+\s+"
                             r"squashfs-root(?:/(.+))?", line)
        require(match, "unexpected SquashFS directory listing")
        mode, uid, gid, size, text = match.groups()
        name, arrow, target = (text or ".").partition(" -> ")
        require(name not in entries and (bool(arrow) == mode.startswith("l")), "ambiguous SquashFS path")
        if arrow:
            CPIO["_safe_symlink"]("/" + name, target)
        entries[name] = Entry(mode, int(uid), int(gid), int(size), target)
    return entries


LIB = str(STAGE["LIB"])
UNIT = str(STAGE["UNITS"])
CHAT = str(PAYLOAD["LIB"])
EXE = str(PAYLOAD["EXE"])
LOCK = str(STAGE["PHOSH_OVERRIDE"])
PAIR = CHAT + "/preview_pair.py"


def additions(mode, usb, paired, *, silent=False, pack=None, builtin=False):
    """Return the reviewed files and links added by compact/stage.py."""
    require(mode in ("akita", "virt") and (not usb or mode == "akita")
            and (not paired or mode == "virt") and (not silent or paired),
            "incompatible compact mode or network option")
    files = {
        "etc/akita-compact-mode": ((mode + "\n").encode(), 0o444),
        "usr/local/bin/akita-start-seat": (NATIVE / "start_seat.py", 0o755),
        LIB + "/first_boot.py": (HERE / "first_boot.py", 0o644),
        "usr/local/lib/akita/connector.py": (NATIVE / "connector.py", 0o644),
        LOCK + "/10-locked.conf": (b"[Service]\nExecStart=\nExecStart=/usr/lib/phosh/phosh --locked\n", 0o644),
        str(PAYLOAD["LAUNCHER"]): (PAYLOAD["SOURCE"] / STAGE["FAVORITE"], 0o644),
    }
    for name in PAYLOAD["ASSETS"]:
        files[CHAT + "/" + name] = (PAYLOAD["SOURCE"] / name, 0o644)
    if builtin:
        files.update(STAGE["TOOLS"]["additions"](pack=pack is not None))
    if paired:
        files[PAIR] = (PAYLOAD["SOURCE"] / "preview_pair.py", 0o644)
    if silent:
        files[CHAT + "/voice_demo.py"] = (HERE / "voice_demo.py", 0o644)
        files[CHAT + "/voice_fixture.py"] = (PAYLOAD["SOURCE"] / "tests/synthetic_app.py", 0o644)
        files[str(PAYLOAD["LAUNCHER"])] = (HERE / "SilentCalls.desktop", 0o644)
    if usb:
        files[LIB + "/ncm.py"] = (HERE / "ncm.py", 0o644)
    links = {**SELECT["LINKS"], "usr/lib/libqrencode.so.4": "libqrencode.so.4.1.1"}
    if pack is not None:
        require(mode == "virt" or usb, "Akita desktop pack without USB")
        for name in ("boot.py", "link.py", "transfer.py"):
            files[f"{LIB}/desk/{name}"] = (HERE / "desk" / name, 0o644)
        files[f"{LIB}/desk/apps.spec"] = (pack, 0o444)
        name = "akita-app-pack.service"
        files[f"{UNIT}/{name}"] = (HERE / "desk" / name, 0o644)
        links[f"{UNIT}/akita-compact.service.requires/{name}"] = "../" + name
    for unit in ("akita-compact", "akita-keypad", *(["akita-compact-ncm"] if usb else [])):
        name = unit + ".service"
        files[f"{UNIT}/{name}"] = (HERE / name, 0o644)
        if unit != "akita-keypad":
            links[f"{UNIT}/multi-user.target.wants/{name}"] = "../" + name
    return files, links


def wireless_profile(entries, content, spec, wifi, regdb):
    """Check the opt-in branch against the original owner inputs and public source."""
    require(wifi.is_absolute() and regdb.is_absolute(), "expected absolute Wi-Fi input directories")
    fw = spec["FW"]
    material = fw["verified"](wifi, fw["WIFI"]) | fw["regulatory_files"](regdb)
    expected = {spec["FW_DIR"] + "/" + p: data for p, data in material.items()}
    expected[spec["MANIFEST"]] = spec["firmware_manifest"](material)
    for path, ref in spec["references"]().items():
        expected[path] = ref.read_bytes() if isinstance(ref, Path) else ref
    for directory in spec["directories"]():
        entry = entries[directory]
        require(entry.uid == entry.gid == 0 and entry.mode == "drwxr-xr-x",
                "unsafe Wi-Fi profile directory")
    for path, perms in spec["additions"]().items():
        entry = entries[path]
        require(entry.uid == entry.gid == 0, "unexpected Wi-Fi file owner")
        if isinstance(perms, str):
            require(entry.mode.startswith("l") and entry.target == perms, "wrong Wi-Fi link or mask")
            continue
        require(entry.mode == stat.filemode(stat.S_IFREG | perms) and 0 < entry.size <= 32 << 20,
                "unexpected Wi-Fi asset mode or size")
        if path in expected:
            require(content(path, 16 << 20) == expected[path], "Wi-Fi source or owner input differs")
        elif path.endswith(".ko"):
            data = content(path, 8 << 20)
            require(data[:7] == b"\x7fELF\x02\x01\x01" and data[16:20] == b"\x01\x00\xb7\x00"
                    and b"vermagic=" + RELEASE.encode() + b" " in data, "unexpected Wi-Fi module")
        elif perms == 0o755:
            elf(content(path, 32 << 20))
    require(spec["DESKTOP"].encode() in content("usr/share/glib-2.0/schemas/gschemas.compiled", 8 << 20),
            "missing Wi-Fi favorite")


def profile(entries, read, mode, usb, *, enroll_build=None, chat_sha256=None, wireless=None,
            silent=False, pack=None, builtin=False):
    files, links = additions(mode, usb, PAIR in entries, silent=silent, pack=pack, builtin=builtin)
    client, supervisor = LIB + "/enroll-client", LIB + "/enroll-supervisor"
    applications = {client, supervisor, EXE, "usr/bin/qrencode", "usr/lib/libqrencode.so.4.1.1"}
    font = "usr/share/fonts/noto/NotoSansKhmer-Regular.ttf"
    names = (set(SELECT["manifest"]()) | {".", LIB, CHAT, LOCK, "usr/share/fonts/noto", font}
             | set(files) | set(links) | applications)
    if builtin:
        names.add(STAGE["TOOLS"]["LIB"])
    if pack is not None:
        names.update({f"{LIB}/desk", f"{UNIT}/akita-compact.service.requires"})
    if wireless is not None:
        require(mode == "akita" and len(wireless) == 2, "unexpected Wi-Fi option")
        spec = runpy.run_path(str(HERE / "wlan/staging.py"))
        added = spec["directories"]() | set(spec["additions"]())
        require(not names & added, "overlapping Wi-Fi assets")
        names.update(added)
    # This closed list leaves no host keys, home contents, enrollment secrets,
    # SSH server or authenticated root receiver. The sshd masks are required.
    require(set(entries) == names, "unexpected compact root inventory")
    directories = {str(Path(name).parent) for name in names} | SELECT["DIRS"]
    for name, item in entries.items():
        if name in directories:
            require(item.mode[0] == "d", "linked or missing compact directory")
        if item.mode[0] == "-":
            expected = SELECT["SETID"].get(name)
            if expected or any(flag in item.mode for flag in "sS"):
                require(expected and item.mode == stat.filemode(stat.S_IFREG | expected)
                        and (item.uid, item.gid) == (0, 0), "unexpected privileged executable")
        if name in links:
            require(item.mode[0] == "l" and item.target == links[name] and item.uid == 0,
                    "wrong compact service or library link")
    home = entries["home/handset"]
    require((home.mode, home.uid, home.gid) == ("drwx------", 1000, 1000), "unsafe handset home")
    for name in SELECT["NEEDED"] | {n for n in names if n.endswith(".ko")}:
        item = entries[name]
        require(item.mode[0] == "-" and item.uid == 0 and item.mode[5] == item.mode[8] == "-"
                and (not item.size if name in SELECT["EMPTY"] else item.size > 0), "unsafe required component")

    def content(name, limit=1 << 20):
        entry = entries[name]
        require(entry.mode.startswith("-") and entry.uid == 0 and entry.size <= limit, "unsafe embedded file")
        data = read(name)
        require(len(data) == entry.size, "truncated embedded file")
        return data

    if wireless is not None:
        wireless_profile(entries, content, spec, *wireless)

    for name, (source, perms) in files.items():
        item = entries[name]
        expected = source.read_bytes() if isinstance(source, Path) else source
        require(item.gid == 0 and item.mode == stat.filemode(stat.S_IFREG | perms)
                and content(name) == expected, "compact marker, startup guards or application sources differ")
        # A matching reference is not enough if the program cannot start
        # on the stage's Python 3.11 runtime. Never execute target code.
        if name.endswith(".py") or expected.startswith(b"#!/usr/bin/python3"):
            with checking("invalid embedded Python source"):
                tree = ast.parse(expected, filename=name, feature_version=(3, 11))
                compile(tree, name, "exec", dont_inherit=True)
    for name in SELECT["ACCOUNTS"] | {"etc/passwd", "usr/lib/os-release"}:
        data = content(name)
        require(SELECT["prepare"](name, data) == data, "unlocked account or retained credential material")
        if name == "etc/passwd":
            records = [line.split(b":") for line in data.splitlines()]
            require(all(len(row) == 7 and row[1] == b"x" for row in records)
                    and [row[0] for row in records if row[2] == b"0"] == [b"root"]
                    and [row[0] for row in records if row[2] == b"1000"] == [b"handset"],
                    "unexpected login records")
    for name in applications:
        item = entries[name]
        require(item.mode == "-rwxr-xr-x" and item.uid == item.gid == 0 and item.size > 0,
                "unexpected application modes")
    for name in ("usr/lib/systemd/systemd", "usr/lib/phosh/phosh", "usr/bin/phoc", "usr/bin/python3.11"):
        item = entries[name]
        require(item.mode.startswith("-rwx") and item.uid == 0 and item.size > 0, "missing startup program")
    require(content(font, 2 << 20).startswith(b"\x00\x01\x00\x00"), "missing Khmer font")
    schemas = content("usr/share/glib-2.0/schemas/gschemas.compiled", 8 << 20)
    require(STAGE["FAVORITE"].encode() in schemas, "missing Mobile Chat favorite")
    if builtin:
        require(all(app.encode() in schemas for app in STAGE["TOOLS"]["preferences"]()[1]),
                "missing built-in launcher settings")
    keypad = content(client)
    service = content(supervisor)
    elf(keypad)
    elf(service)
    require(b"Akita PIN setup\0" in keypad and (b"touch-event\0" in keypad) == (mode == "akita")
            and all((s in keypad) == (mode == "virt") for s in (
                b"/etc/akita-compact-mode\0", b"akita.lab=virt\0", b"akita.panel=portrait\0"))
            and ("/" + client).encode()+b"\0" in service, "unexpected keypad variant or supervisor")
    if enroll_build is not None:
        variant = "enroll-client-virt" if mode == "virt" else "akita-enroll-client"
        for data, reference in ((keypad, variant), (service, "enroll-supervisor")):
            require(data == regular(enroll_build / reference, 1 << 20).read_bytes(),
                    "enrollment reference differs")
    chat = content(EXE, 64 << 20)
    PAYLOAD["VERIFY"]["check_elf"](chat)
    if silent:
        STAGE["voice_helper"](chat)
    if chat_sha256 is not None:
        require(hashlib.sha256(chat).hexdigest() == chat_sha256.lower(), "Mobile Chat reference differs")


def verify(args, work):
    board = args.board.absolute()
    require(stat.S_ISDIR(board.lstat().st_mode), "invalid builder directory")
    with checking("package, pinned AOSP unpacker or Akita handoff audit failed"):
        image = (board / RAMDISK if args.ramdisk_only else
                 package(work, board, args.package.absolute(), args.unpack_bootimg.absolute()))
    with checking("ramdisk decompression or newc validation failed"):
        root = ramdisk(work, image, board)

    def inspect(*options):
        result = subprocess.run([args.unsquashfs, "-no-progress", "-processors", "1", *options],
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                env={**os.environ, "LC_ALL": "C"}, cwd=work, timeout=60)
        require(result.returncode == 0, "SquashFS inspection failed")
        return result.stdout

    with checking("unsquashfs or root inventory unavailable"):
        metadata = listing(inspect("-lln", root))
    with checking("profile assets, accounts or program verification failed"):
        profile(metadata, lambda name: inspect("-cat", root, name), args.mode, args.usb_network,
                enroll_build=args.enroll_build, chat_sha256=args.chat_sha256, wireless=args.wifi_lan,
                silent=args.silent_calls, builtin=args.built_in_apps,
                pack=STAGE["app_spec"](args.app_pack, program=args.unsquashfs)
                if args.app_pack else None)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("board", type=Path, help="Private reference directory from the builder")
    parser.add_argument("package", type=Path, nargs="?", help="Unsigned five-image package")
    parser.add_argument("--built-in-apps", action="store_true", help="Require the built-in handset applications")
    parser.add_argument("--unpack-bootimg", type=Path, help="Pinned AOSP unpack_bootimg.py")
    parser.add_argument("--mode", choices=("akita", "virt"), default="akita")
    parser.add_argument("--silent-calls", action="store_true", help="Require the virtual pair's silent call preview")
    parser.add_argument("--app-pack", nargs=2, metavar=("APPS", "SHA256"),
                        help="Check the desktop layer and its exact embedded pin and receiver")
    parser.add_argument("--usb-network", action="store_true", help="Require the optional Akita USB network service")
    parser.add_argument("--wifi-lan", type=Path, nargs=2, metavar=("WIFI", "REGDB"),
                        help="Require the Akita Wi-Fi panel and compare private firmware and regulatory inputs")
    parser.add_argument("--ramdisk-only", action="store_true", help="Check just the embedded ramdisk and root")
    parser.add_argument("--unsquashfs", default="unsquashfs", help="unsquashfs executable name or absolute path")
    parser.add_argument("--enroll-build", type=Path, help="Compare both installed keypad programs to this build")
    parser.add_argument("--chat-sha256", help="Check the installed chat executable against a trusted digest")
    args = parser.parse_args(argv)
    if args.silent_calls and args.mode != "virt":
        parser.error("--silent-calls requires --mode virt")
    if args.usb_network and args.mode != "akita":
        parser.error("--usb-network requires --mode akita")
    if args.wifi_lan and args.mode != "akita":
        parser.error("--wifi-lan requires --mode akita")
    if args.app_pack and args.mode == "akita" and not args.usb_network:
        parser.error("--app-pack on Akita requires --usb-network")
    if args.ramdisk_only:
        if args.package or args.unpack_bootimg:
            parser.error("--ramdisk-only takes only the builder directory")
    elif not args.package or not args.unpack_bootimg:
        parser.error("specify the package and --unpack-bootimg or use --ramdisk-only")
    if args.chat_sha256 and not re.fullmatch("[A-Fa-f0-9]{64}", args.chat_sha256):
        parser.error("expected a SHA-256 digest")
    mask = os.umask(0o077)
    try:
        with tempfile.TemporaryDirectory(prefix="compact-audit-") as tmp:
            verify(args, Path(tmp))
    except Refused as exc:
        print(f"Compact verification failed. {exc}.", file=sys.stderr)
        return 1
    except Exception:
        # Never relay arbitrary archive data, traceback, host paths or tool diagnostics.
        print("Compact verification failed. Check the inputs, pinned tools and compact profile.", file=sys.stderr)
        return 1
    finally:
        os.umask(mask)
    scope = "Embedded ramdisk" if args.ramdisk_only else "Unsigned Akita package and embedded ramdisk"
    print(f"{scope} passed offline checks. Profile {args.mode}. "
          f"USB network {args.usb_network}. Wi-Fi panel {bool(args.wifi_lan)}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
