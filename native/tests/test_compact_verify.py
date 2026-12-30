# SPDX-License-Identifier: GPL-2.0-only
"""Synthetic offline compact package checks. No mounts, guest execution or credentials."""
from contextlib import redirect_stderr
from hashlib import sha256
import io
import json
from pathlib import Path
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from compact import verify as v


ROOT = b"hsqs" + bytes(range(256))*32


def elf(extra=b""):
    data = bytearray(4096)
    data[:7] = b"\x7fELF\2\1\1"
    struct.pack_into("<HHIQQ", data, 16, 2, 183, 1, 0x10100, 64)
    struct.pack_into("<HHH", data, 52, 64, 56, 1)
    struct.pack_into("<IIQQQQQQ", data, 64, 1, 5, 0, 0x10000, 0, 4096, 4096, 4096)
    data[256:256+len(extra)] = extra
    return bytes(data)


def record(name, mode, data=b"", uid=0, links=1):
    path = name.encode() + b"\0"
    fields = (1, mode, uid, 0, links, 0, len(data), 0, 0, 0, 0, len(path), 0)
    header = b"070701" + b"".join(f"{n:08x}".encode() for n in fields) + path
    return header + bytes(-len(header) % 4) + data + bytes(-len(data) % 4)


def archive(**replace):
    files = {name: (0o40755, b"") for name in (".", "bin", "dev", "etc", "newroot", "proc", "run", "sys")}
    files.update({"bin/" + a: (0o120777, b"busybox") for a in v.LINKS})
    files.update({
        "init": (0o100755, (v.HERE / "init").read_bytes()), "bin/busybox": (0o100755, elf()),
        "etc/kernel.release": (0o100600, (v.RELEASE + "\n").encode()),
        "etc/root.spec": (0o100600, f"{len(ROOT)} {sha256(ROOT).hexdigest()}\n".encode()),
        "root.sqfs": (0o100600, ROOT),
    })
    files.update(replace)
    return b"".join(record(name, *parts) for name, parts in files.items()) + record("TRAILER!!!", 0)


def fixture(mode="akita", usb=False, paired=False, *, silent=False, pack=None, builtin=False):
    additions, links = v.additions(mode, usb, paired, silent=silent, pack=pack, builtin=builtin)
    data = {
        "etc/shadow": b"root:!:1:0:99999:7:::\nhandset:!:1:0:99999:7:::\n",
        "etc/gshadow": b"root:!::\nhandset:!::\n",
        "etc/passwd": b"root:x:0:0::/root:/bin/sh\nhandset:x:1000:1000::/home/handset:/bin/sh\n",
        "usr/lib/os-release": b"ID=manjaro-arm\n",
        "usr/share/glib-2.0/schemas/gschemas.compiled": v.STAGE["FAVORITE"].encode(),
        "usr/share/fonts/noto/NotoSansKhmer-Regular.ttf": b"\0\1\0\0font",
    }
    keypad = (b"touch-event\0" if mode == "akita" else
              b"/etc/akita-compact-mode\0akita.lab=virt\0akita.panel=portrait\0")
    executables = {
        v.LIB + "/enroll-client": elf(b"Akita PIN setup\0" + keypad),
        v.LIB + "/enroll-supervisor": elf(("/" + v.LIB + "/enroll-client\0").encode()),
        v.EXE: elf(b"--voice-version\0voice_frame\0" if silent else b""),
        "usr/bin/qrencode": elf(), "usr/lib/libqrencode.so.4.1.1": elf(),
        "usr/lib/systemd/systemd": elf(), "usr/lib/phosh/phosh": elf(),
        "usr/bin/phoc": elf(), "usr/bin/python3.11": elf(),
    }
    if builtin:
        data["usr/share/glib-2.0/schemas/gschemas.compiled"] += b"\0".join(
            n.encode() for n in v.STAGE["TOOLS"]["preferences"]()[1])
    data.update(executables)
    for name, (source, _) in additions.items():
        data[name] = source.read_bytes() if isinstance(source, Path) else source
    names = set(v.SELECT["manifest"]()) | set(links) | set(data)
    dirs = {str(Path(n).parent) for n in names} | v.SELECT["DIRS"]
    entries = {}
    for name in names | dirs:
        if name in dirs:
            entries[name] = v.Entry("drwxr-xr-x", 0, 0, 50)
        elif name in links:
            entries[name] = v.Entry("lrwxrwxrwx", 0, 0, len(links[name]), links[name])
        else:
            perms = additions[name][1] if name in additions else 0o755 if name in executables else 0o644
            perms = v.SELECT["SETID"].get(name, perms)
            size = 0 if name in v.SELECT["EMPTY"] else len(data.get(name, b"x"))
            entries[name] = v.Entry(stat.filemode(stat.S_IFREG | perms), 0, 0, size)
    entries["home/handset"] = v.Entry("drwx------", 1000, 1000, 50)
    return entries, data


class NewcTests(unittest.TestCase):
    def parse(self, data):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "from-package"
            v.newc(io.BytesIO(data), root)
            self.assertEqual(root.read_bytes(), ROOT)

    def test_complete_and_canonical(self):
        self.parse(archive() + bytes(100))
        self.parse(archive(**{"./bin/cat": (0o120777, b"busybox")}).replace(
            record("bin/cat", 0o120777, b"busybox"), b"", 1))

    def test_reject_unsafe_or_additional_entries(self):
        raw = archive()
        for bad in (raw + b"other archive", raw[:-1], record("bin", 0o40755) + raw,
                    record("../extra", 0o100600) + raw, record("etc/host", 0o100600) + raw,
                    archive(init=(0o100755, b"unknown")), archive(**{"bin/ip": (0o120777, b"../x")}),
                    archive(**{"root.sqfs": (0o100600, ROOT, 1)}),
                    archive(**{"root.sqfs": (0o100600, ROOT, 0, 2)})):
            with self.assertRaises(ValueError):
                self.parse(bad)

    def test_root_release_and_busybox(self):
        dynamic = bytearray(elf())
        struct.pack_into("<H", dynamic, 56, 2)
        struct.pack_into("<I", dynamic, 120, 3)
        for name, entry in (("root.sqfs", (0o100600, ROOT[:-1])),
                            ("root.sqfs", (0o100600, ROOT[:-1]+b"x")),
                            ("etc/root.spec", (0o100600, b"1 deadbeef\n")),
                            ("etc/kernel.release", (0o100600, b"unrelated\n")),
                            ("bin/busybox", (0o100755, bytes(dynamic)))):
            with self.assertRaises(ValueError):
                self.parse(archive(**{name: entry}))

    @unittest.skipUnless(shutil.which("lz4"), "requires lz4")
    def test_real_legacy_lz4_and_builder_reference(self):
        with tempfile.TemporaryDirectory() as tmp:
            board = Path(tmp)
            image = board / v.RAMDISK
            image.write_bytes(subprocess.check_output(["lz4", "-l", "-q", "-c"], input=archive()))
            for n, value in enumerate((ROOT, ROOT[:-8])):
                work = board / str(n)
                work.mkdir()
                (board / "root.sqfs").write_bytes(value)
                if n:
                    with self.assertRaisesRegex(ValueError, "builder root"):
                        v.ramdisk(work, image, board)
                else:
                    self.assertEqual(v.ramdisk(work, image, board).read_bytes(), ROOT)


class ProfileTests(unittest.TestCase):
    def test_compact_apps_are_pinned_and_require_opt_in(self):
        for mode, pack in (("virt", None), ("akita", None), ("virt", b"packed\n"), ("akita", b"packed\n")):
            usb, pair = mode == "akita", mode == "virt"
            entries, data = fixture(mode, usb, pair, builtin=True, pack=pack)
            v.profile(entries, data.__getitem__, mode, usb, builtin=True, pack=pack)
            with self.assertRaises(ValueError):
                v.profile(entries, data.__getitem__, mode, usb, pack=pack)
            for name in (v.LIB + "/apps/launcher.py", v.LIB + "/apps/calc.svg", v.LIB + "/apps/landscape.py",
                         "usr/share/applications/org.manjaro.MobileFiles.desktop"):
                changed = {**data, name: b"!" + data[name][1:]}
                with self.subTest(mode=mode, name=name), self.assertRaises(ValueError):
                    v.profile(entries, changed.__getitem__, mode, usb, builtin=True, pack=pack)
        entries, data = fixture()
        with self.assertRaises(ValueError):
            v.profile(entries, data.__getitem__, "akita", False, builtin=True)

    def test_wireless_profile_compares_all_six_private_files_and_public_sources(self):
        spec = v.runpy.run_path(str(v.HERE / "wlan/staging.py"))
        material = {name: ("fixture-" + name).encode() for name in spec["FW_NAMES"]}
        fw = spec["FW"]
        fw["verified"] = lambda path, names: {name: material[name] for name in names}
        fw["regulatory_files"] = lambda path: {k: d for k, d in material.items() if k.startswith("regulatory.")}
        entries, data = fixture("akita", True)
        for name in spec["directories"]():
            entries[name] = v.Entry("drwxr-xr-x", 0, 0, 64)
        for name, source in spec["references"]().items():
            data[name] = source.read_bytes() if isinstance(source, Path) else source
        data.update({spec["FW_DIR"] + "/" + k: d for k, d in material.items()})
        data[spec["MANIFEST"]] = spec["firmware_manifest"](material)
        for name, mode in spec["additions"]().items():
            if isinstance(mode, str):
                entries[name] = v.Entry("lrwxrwxrwx", 0, 0, len(mode), mode)
                continue
            if name.endswith(".ko"):
                module = bytearray(elf(f"vermagic={v.RELEASE} ".encode()))
                module[16] = 1
                data[name] = bytes(module)
            data.setdefault(name, elf() if mode == 0o755 else b"asset")
            entries[name] = v.Entry(stat.filemode(stat.S_IFREG | mode), 0, 0, len(data[name]))
        schemas = "usr/share/glib-2.0/schemas/gschemas.compiled"
        data[schemas] += spec["DESKTOP"].encode()
        entries[schemas] = entries[schemas]._replace(size=len(data[schemas]))
        private = [Path("/wifi"), Path("/regdb")]
        with self.assertRaises(ValueError):
            v.profile(entries, data.__getitem__, "akita", True)
        with patch.object(v.runpy, "run_path", return_value=spec):
            v.profile(entries, data.__getitem__, "akita", True, wireless=private)
            for path in (spec["MANIFEST"], spec["LIB"] + "/control.py", spec["LIB"] + "/panel.py",
                         *(spec["FW_DIR"] + "/" + name for name in spec["FW_NAMES"])):
                with self.subTest(path=path), patch.dict(data, {path: bytes(len(data[path]))}), \
                        self.assertRaises(ValueError):
                    v.profile(entries, data.__getitem__, "akita", True, wireless=private)
            for name in spec["MASKS"]:
                with patch.dict(entries, {name: entries[name]._replace(target="/tmp")}), self.assertRaises(ValueError):
                    v.profile(entries, data.__getitem__, "akita", True, wireless=private)
            with self.assertRaises(ValueError):
                v.profile(entries, data.__getitem__, "virt", False, wireless=private)

    def test_catalog_and_complete_profiles(self):
        for mode, usb, paired in (("akita", False, False), ("akita", True, False),
                                  ("virt", False, False), ("virt", False, True)):
            entries, data = fixture(mode, usb, paired)
            rows = []
            for name, entry in entries.items():
                path = "squashfs-root" + ("" if name == "." else "/" + name)
                link = " -> " + entry.target if entry.target else ""
                rows.append(f"{entry.mode} {entry.uid}/{entry.gid} {entry.size} 2026-01-01 12:00 {path}{link}")
            parsed = v.listing("\n".join(rows).encode())
            self.assertEqual(parsed, entries)
            v.profile(parsed, data.__getitem__, mode, usb, chat_sha256=sha256(data[v.EXE]).hexdigest())
            with self.assertRaises(ValueError):
                v.profile(parsed, data.__getitem__, mode, not usb)
            with self.assertRaises(ValueError):
                v.profile(parsed, data.__getitem__, "virt" if mode == "akita" else "akita", False)

    def test_silent_preview_is_strictly_opt_in_and_virtual(self):
        entries, data = fixture("virt", paired=True, silent=True)
        v.profile(entries, data.__getitem__, "virt", False, silent=True)
        regular_chat = data[v.EXE].replace(b"voice_frame", b"other_frame")
        with self.assertRaisesRegex(ValueError, "voice-enabled"):
            v.profile(entries, {**data, v.EXE: regular_chat}.__getitem__, "virt", False, silent=True)
        with self.assertRaises(ValueError):
            v.profile(entries, data.__getitem__, "virt", False)
        for mode, paired in (("virt", False), ("akita", False), ("akita", True)):
            with self.assertRaises(ValueError):
                v.additions(mode, False, paired, silent=True)
        for key in (v.CHAT + "/voice_demo.py", v.CHAT + "/voice_fixture.py", str(v.PAYLOAD["LAUNCHER"])):
            changed = {**data, key: b"X" * len(data[key])}
            with self.assertRaises(ValueError):
                v.profile(entries, changed.__getitem__, "virt", False, silent=True)
        plain, regular = fixture("virt", paired=True)
        with self.assertRaises(ValueError):
            v.profile(plain, regular.__getitem__, "virt", False, silent=True)

    def test_broken_receiver_is_refused_even_if_reference_matches(self):
        spec = b"222222222 " + b"a" * 64 + b"\n"
        files, links = v.additions("virt", False, True, pack=spec)
        name = v.LIB + "/desk/boot.py"
        # A reference with a syntax error or a construct requiring a
        # newer Python version would otherwise pass byte comparison.
        for text in (b"print() from None\n", b"return 1\n", b"type Literal = str\n"):
            files[name] = text, 0o644
            with patch.object(v, "additions", return_value=(files, links)):
                entries, data = fixture("virt", False, True, pack=spec)
                with self.assertRaisesRegex(ValueError, "invalid embedded Python"):
                    v.profile(entries, data.__getitem__, "virt", False, pack=spec)

    def test_desktop_pack_requires_exact_opt_in_and_receiver(self):
        spec = b"222222222 " + b"a" * 64 + b"\n"
        with self.assertRaises(ValueError):
            v.additions("akita", False, False, pack=spec)
        for mode, usb in (("akita", True), ("virt", False)):
            entries, data = fixture(mode, usb, mode == "virt", pack=spec)
            v.profile(entries, data.__getitem__, mode, usb, pack=spec)
            with self.assertRaises(ValueError):
                v.profile(entries, data.__getitem__, mode, usb)
            for name in ("boot.py", "link.py", "transfer.py", "apps.spec"):
                key = v.LIB + "/desk/" + name
                changed = {**data, key: b"x" * len(data[key])}
                with self.assertRaises(ValueError):
                    v.profile(entries, changed.__getitem__, mode, usb, pack=spec)
            name = "akita-app-pack.service"
            self.assertIn(b"Before=akita-compact.service\n", data[v.UNIT + "/" + name])
            link = entries.pop(v.UNIT + "/akita-compact.service.requires/" + name)
            with self.assertRaises(ValueError):
                v.profile(entries, data.__getitem__, mode, usb, pack=spec)
            entries[v.UNIT + "/multi-user.target.wants/" + name] = link
            with self.assertRaises(ValueError):
                v.profile(entries, data.__getitem__, mode, usb, pack=spec)

    def test_credentials_personal_keys_and_hidden_services(self):
        entries, data = fixture()
        for name in ("etc/ssh/ssh_host_ed25519_key", "root/.ssh/authorized_keys", "home/handset/.identity",
                     "usr/bin/sshd", v.PAIR, v.UNIT + "/multi-user.target.wants/akita-keypad.service"):
            with self.assertRaises(ValueError):
                v.profile({**entries, name: v.Entry("-rw-------", 0, 0, 100)}, data.__getitem__, "akita", False)
        for name in ("etc/shadow", "etc/gshadow"):
            for lock in (b"*", b"x", b"!fixture"):
                changed = {**data, name: data[name].replace(b"!", lock)}
                metadata = {**entries, name: entries[name]._replace(size=len(changed[name]))}
                with self.assertRaises(ValueError):
                    v.profile(metadata, changed.__getitem__, "akita", False)

    def test_guards_locked_startup_and_owning_modes(self):
        entries, data = fixture()
        for name in ("etc/akita-compact-mode", "usr/local/bin/akita-start-seat", v.LIB + "/first_boot.py",
                     v.LOCK + "/10-locked.conf", v.UNIT + "/akita-compact.service", v.CHAT + "/app.py",
                     v.CHAT + "/voice_lab.py", v.CHAT + "/voice_alsa.py"):
            edited = {**data, name: b"x" + data[name][1:]}
            with self.assertRaises(ValueError):
                v.profile(entries, edited.__getitem__, "akita", False)
        for name, change in (("etc/akita-compact-mode", {"mode": "-rw-r--r--"}), ("etc/machine-id", {"size": 2}),
                             (v.UNIT+"/sshd.service", {"target": "sshd.service"}), (v.EXE, {"uid": 1000})):
            metadata = {**entries, name: entries[name]._replace(**change)}
            with self.assertRaises(ValueError):
                v.profile(metadata, data.__getitem__, "akita", False)

    def test_authentic_enrollment_variant_and_binary_references(self):
        entries, data = fixture()
        client = v.LIB + "/enroll-client"
        _, other = fixture("virt")
        with self.assertRaisesRegex(ValueError, "keypad"):
            v.profile(entries, {**data, client: other[client]}.__getitem__, "akita", False)
        with self.assertRaisesRegex(ValueError, "reference"):
            v.profile(entries, data.__getitem__, "akita", False, chat_sha256="a"*64)
        with tempfile.TemporaryDirectory() as tmp:
            build = Path(tmp)
            (build / "akita-enroll-client").write_bytes(data[client])
            (build / "enroll-supervisor").write_bytes(data[v.LIB + "/enroll-supervisor"])
            v.profile(entries, data.__getitem__, "akita", False, enroll_build=build)
            (build / "akita-enroll-client").write_bytes(other[client])
            with self.assertRaisesRegex(ValueError, "reference"):
                v.profile(entries, data.__getitem__, "akita", False, enroll_build=build)

    def test_unsafe_listing(self):
        line = b"lrwxrwxrwx 0/0 7 2026-01-01 00:00 squashfs-root/bin -> usr/bin\n"
        for bad in (line*2, line.replace(b"usr/bin", b"../outside"), line.replace(b" -> ", b" ")):
            with self.assertRaises(ValueError):
                v.listing(bad)


class PackageTests(unittest.TestCase):
    def test_manifest_and_actual_unpacked_inputs_are_both_required(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            board, source = root / "builder", root / "original"
            board.mkdir()
            source.mkdir()
            for name in v.BUILD["LIMITS"]:
                (source / name).write_bytes(b"fixture")
            (source / "dtbo.img").write_bytes(struct.pack(">10I", 1, 68, 32, 32, 1, 32, 4096, 0, 4, 64)
                                              .ljust(4096, b"\0"))
            inputs = {}
            for kind, name, data in (("kernel", "Image", b"Linux version "+v.RELEASE.encode()+b" fixture"),
                                     ("dtb", "zuma-akita.dtb", b"dtb"), ("initramfs", v.RAMDISK, b"ramdisk")):
                (board / name).write_bytes(data)
                inputs[kind] = {"size": len(data), "sha256": sha256(data).hexdigest()}
            manifest = source / "MANIFEST.json"
            manifest.write_text(json.dumps({"inputs": inputs}))
            unpack = root / "unpack.py"
            unpack.write_bytes(b"fixture")

            def checked(work, args, stage, **opts):
                if stage == "unpack" and args[-1] == "vendor_kernel_boot":
                    (work / "vendor_kernel_boot").mkdir()
                    (work / "vendor_kernel_boot/dtb").write_bytes(b"dtb")
                    (work / "vendor_kernel_boot/vendor_ramdisk00").write_bytes(payload)
                elif stage == "kernel decompression":
                    opts["stdout"].write((board / "Image").read_bytes())

            with patch.dict(v.HANDOFF, pin_unpacker=lambda source, work: source,
                            validate_package=lambda *args: None, checked=checked):
                for i, payload in enumerate((b"ramdisk", b"altered", b"ramdisk")):
                    work = root / str(i)
                    work.mkdir()
                    if i == 2:
                        (board / "Image").write_bytes(b"wrong")
                    if i == 0:
                        self.assertEqual(v.package(work, board, source, unpack).read_bytes(), b"ramdisk")
                    else:
                        with self.assertRaisesRegex(ValueError, "unpacked" if i == 1 else "manifest"):
                            v.package(work, board, source, unpack)

    def test_no_private_diagnostics_and_incompatible_cli(self):
        report = io.StringIO()
        with redirect_stderr(report), patch.object(v, "verify", side_effect=ValueError("private content")):
            self.assertEqual(v.main(["reference", "--ramdisk-only"]), 1)
            with self.assertRaises(SystemExit):
                v.main(["reference", "--ramdisk-only", "--mode", "virt", "--usb-network"])
            with self.assertRaises(SystemExit):
                v.main(["reference", "--ramdisk-only", "--mode", "virt", "--wifi-lan", "/one", "/two"])
            with self.assertRaises(SystemExit):
                v.main(["reference", "unsigned"])
        self.assertNotIn("private content", report.getvalue())


if __name__ == "__main__":
    unittest.main()
