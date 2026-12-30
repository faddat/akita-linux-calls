# SPDX-License-Identifier: GPL-2.0-only
"""Offline app pack policy tests using invented listings and an inert file."""
import hashlib
import io
import os
from pathlib import Path
import posixpath
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from compact.desk import verify_pack as pack  # noqa: E402


REG = ("-rw-r--r--", 42, "")
EXE = ("-rwxr-xr-x", 500, "")
DIR = ("drwxr-xr-x", 99, "")
MARKER = b"akita-apps-1\n"
ALIASES = {
    "usr/bin/gnome-characters": "../share/org.gnome.Characters/org.gnome.Characters",
    "usr/bin/gnome-maps": "../share/gnome-maps/org.gnome.Maps",
}


def link(target):
    return "lrwxrwxrwx", len(target.encode()), target


def entries(samples=None):
    files = {name: REG for name in pack.DESKTOPS | pack.PACK["LOCAL"]}
    files["format"] = (REG[0], len(MARKER), "")
    files["usr/local/bin/akita-dialer"] = EXE
    files.update({name: EXE for name in pack.PROGRAMS | pack.PACK["SIP"]})
    for name, target in ALIASES.items():
        files[name] = link(target)
        files[posixpath.normpath("usr/bin/" + target)] = EXE
    files["usr/share/icons/Test folder/ខ្មែរ.svg"] = REG
    files["usr/lib/libthing.so.4"] = REG
    files["usr/lib/libthing.so"] = link("libthing.so.4")
    if samples:
        files.update({name: (REG[0], len(value), "") for name, value in samples.items()})
    for name in list(files):
        while name:
            name = posixpath.dirname(name)
            files[name] = DIR
    return files


def inventory(files):
    data = bytearray()
    for name, (mode, size, target) in sorted(files.items()):
        path = "squashfs-root" + ("/" + name if name else "")
        if target:
            path += " -> " + target
        data.extend(f"{mode} 0/0  {size:9} 1970-01-01 00:00 {path}\n".encode())
    return bytes(data)


class Inventory(unittest.TestCase):
    def test_valid_aliases_and_selection(self):
        files = pack.listing(inventory(entries()))
        self.assertIn("usr/share/applications/org.akita.Calls.desktop", files)
        for name, target in ALIASES.items():
            self.assertEqual(files[name], link(target))

    def test_empty_base_directory_can_be_populated_but_not_a_base_file(self):
        files = entries()
        files["usr/share/mime"] = files["usr/share/mime/audio"] = DIR
        files["usr/share/mime/audio/example.xml"] = REG
        pack.listing(inventory(files))
        files["usr/share/mime/mime.cache"] = DIR
        files["usr/share/mime/mime.cache/example.xml"] = REG
        with self.assertRaises(ValueError):
            pack.listing(inventory(files))

    def test_required_files_and_parents(self):
        for name in ("", "format", "usr/bin", "usr/local/bin/akita-dialer", "usr/bin/nautilus",
                     "usr/bin/baresip", "usr/lib/baresip/modules/opus.so", "usr/local/lib/akita/dialer/app.py",
                     "usr/local/share/akita/start/index.html", "usr/share/applications/org.gnome.Music.desktop",
                     "usr/share/gnome-maps/org.gnome.Maps", "usr/bin/gnome-characters"):
            files = entries()
            del files[name]
            with self.subTest(name=name), self.assertRaises(ValueError):
                pack.listing(inventory(files))

    def test_unsafe_modes_overlaps_or_unexpected_artifacts(self):
        for name, value in (
            ("usr", ("drwxrwxr-x", 0, "")), ("usr/bin/nautilus", REG),
            ("usr/bin/gnome-maps", link("../share/gnome-maps/other")),
            ("usr/share/gnome-maps/org.gnome.Maps", REG),
            ("usr/lib/libthing.so.4", ("-rwsr-xr-x", 1, "")),
            ("usr/lib/libthing.so.4", ("crw-r--r--", 1, "")),
            ("usr/lib/libthing.so.4", (REG[0], 160 * pack.MIB + 1, "")),
            ("usr/share/icons/.private", REG), ("usr/share/icons/../other", REG),
            ("usr/share/icons/ secret", REG), ("usr/share/icons/a -> b", REG),
            ("usr/share/icons/note.pyc", REG), ("usr/share/icons/data.key", REG),
            ("usr/share/icons//item", REG), ("usr/share/icons/empty", DIR),
            ("usr/lib/dconf-service", EXE), ("usr/bin/sh", EXE), ("format", EXE),
            ("samples/Music/Unexpected.flac", REG), ("usr/lib/libthing.so", link("/usr/lib/libthing.so.4")),
            ("usr/lib/libthing.so", link("../../etc/shadow")), ("usr/lib/libthing.so", link("libthing.so")),
            ("usr/lib/libthing.so", link("./libthing.so.4")),
            ("usr/lib/libthing.so", ("lrwxrwxrwx", 1, "libthing.so.4")),
        ):
            files = entries()
            files[name] = value
            with self.subTest(name=name, value=value), self.assertRaises(ValueError):
                pack.listing(inventory(files))

    def test_ambiguous_truncated_or_non_numeric_listing(self):
        good = inventory(entries())
        for bad in (good[:-1], good + good, good.replace(b"0/0", b"0/1", 1),
                    good.replace(b"0/0", b"root/root", 1), good + b"\n",
                    good.replace(b"0/0", b"1/0", 1), good.replace(b"\n", b"\r\n", 1),
                    good.replace(b"squashfs-root", b"squashfs-root/.", 1),
                    good.replace(b" -> ", b" -> x -> ", 1)):
            with self.assertRaises(ValueError):
                pack.listing(bad)


class Verify(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.path = self.root / "apps.sqfs"
        data = b"hsqs" + bytes(pack.MIB - 4)
        self.digest = hashlib.sha256(data).hexdigest()
        self.path.write_bytes(data)
        self.path.chmod(0o600)
        self.contents = {None: inventory(entries()), "format": MARKER}

    def inspect(self, fd, limit, member=None, *, program="unsquashfs"):
        self.assertTrue(os.path.samestat(os.fstat(fd), self.path.stat()))
        self.assertLessEqual(len(self.contents[member]), limit)
        return self.contents[member]

    def verify(self):
        with patch.object(pack, "inspect", side_effect=self.inspect):
            return pack.verify(self.path, self.digest)

    def test_exact_spec_and_sudo_origin(self):
        expected = f"1048576 {self.digest}\n".encode()
        self.assertEqual(self.verify(), expected)
        uid = self.path.stat().st_uid
        with patch.object(pack.os, "geteuid", return_value=0), patch.dict(os.environ, SUDO_UID=str(uid)):
            self.assertEqual(self.verify(), expected)
        with patch.object(pack.os, "geteuid", return_value=uid + 1), patch.dict(os.environ, SUDO_UID=str(uid)):
            with self.assertRaises(ValueError):
                self.verify()

    def test_refuse_before_tool_invocation(self):
        other = self.root / "other"
        other.symlink_to(self.path)
        parent = self.root / "linked"
        parent.symlink_to(self.root, target_is_directory=True)
        with patch.object(pack, "inspect") as inspect:
            for path in (Path("apps.sqfs"), self.root, other, parent / self.path.name):
                with self.subTest(path=path.name), self.assertRaises((ValueError, OSError)):
                    pack.verify(path, self.digest)
            for digest in ("0" * 64, "0" * 63, self.digest.upper(), self.digest + "\n"):
                with self.assertRaises(ValueError):
                    pack.verify(self.path, digest)
            for mode in (0o400, 0o640, 0o660, 0o700):
                self.path.chmod(mode)
                with self.assertRaises(ValueError):
                    pack.verify(self.path, self.digest)
            self.path.chmod(0o600)
            os.link(self.path, self.root / "duplicate")
            with self.assertRaises(ValueError):
                pack.verify(self.path, self.digest)
            (self.root / "duplicate").unlink()
            with self.path.open("r+b") as stream:
                stream.truncate(pack.MIB - 1)
            with self.assertRaises(ValueError):
                pack.verify(self.path, hashlib.sha256(self.path.read_bytes()).hexdigest())
            self.path.write_bytes(bytes(pack.MIB))
            with self.assertRaises(ValueError):
                pack.verify(self.path, hashlib.sha256(self.path.read_bytes()).hexdigest())
            inspect.assert_not_called()

    def test_marker_and_all_or_no_samples(self):
        self.contents["format"] = MARKER.replace(b"1", b"2")
        with self.assertRaises(ValueError):
            self.verify()
        self.contents["format"] = MARKER
        samples = {name: bytes([i]) * 23 for i, name in enumerate(pack.SAMPLES)}
        self.contents[None] = inventory(entries(samples))
        self.contents.update(samples)
        with self.assertRaises(ValueError):
            self.verify()
        expected = {name: hashlib.sha256(data).hexdigest() for name, data in samples.items()}
        with patch.dict(pack.SAMPLES, expected):
            self.assertEqual(self.verify(), f"1048576 {self.digest}\n".encode())
            samples.popitem()
            self.contents[None] = inventory(entries(samples))
            with self.assertRaises(ValueError):
                self.verify()

    def test_changed_source_is_rejected(self):
        def change(fd, limit, member=None, *, program="unsquashfs"):
            result = self.inspect(fd, limit, member)
            if member == "format":
                self.path.chmod(0o644)
            return result

        with patch.object(pack, "inspect", side_effect=change), self.assertRaises(ValueError):
            pack.verify(self.path, self.digest)

    def test_bounded_numeric_tool_and_member_reads(self):
        with patch.object(pack.subprocess, "Popen") as popen, \
                patch.object(pack.select, "select", return_value=([1], [], [])), self.path.open("rb") as src:
            child = popen.return_value.__enter__.return_value
            child.wait.return_value = child.poll.return_value = 0
            for member in (None, "format"):
                child.stdout = io.BytesIO(b"ok")
                self.assertEqual(pack.inspect(src.fileno(), 2, member, program="/tools/unsquashfs"), b"ok")
                argv = popen.call_args.args[0]
                self.assertEqual(argv[0], "/tools/unsquashfs")
                options = popen.call_args.kwargs
                self.assertEqual(options["env"]["LC_ALL"], "C")
                self.assertEqual(options["pass_fds"], (src.fileno(),))
                self.assertEqual(options["stdin"], subprocess.DEVNULL)
                self.assertEqual(options["stderr"], subprocess.DEVNULL)
                self.assertIn("-cat" if member else "-lln", argv)
                self.assertNotIn(str(self.path), argv)
            child.stdout = io.BytesIO(b"too long")
            child.poll.return_value = None
            with self.assertRaises(ValueError):
                pack.inspect(src.fileno(), 2, "format")
            child.kill.assert_called_once()
            child.stdout = MagicMock()
            pack.select.select.return_value = ([], [], [])
            with self.assertRaises(ValueError):
                pack.inspect(src.fileno(), 2)
            child.stdout.read.assert_not_called()


if __name__ == "__main__":
    unittest.main()
