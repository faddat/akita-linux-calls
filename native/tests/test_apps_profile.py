# SPDX-License-Identifier: GPL-2.0-only
"""Private fake app trees only. Never run chroot, media tools or packaged code."""

from ast import literal_eval
from configparser import ConfigParser
from contextlib import ExitStack, redirect_stdout
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
import io
import os
from pathlib import Path
import stat
import struct
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import call, patch


APPS = Path(__file__).resolve().parents[1] / "apps"
spec = spec_from_file_location("apps_profile", APPS / "profile.py")
profile = module_from_spec(spec)
spec.loader.exec_module(profile)
payload = SimpleNamespace(**profile.PAYLOAD)

CHAT = "org.manjaro.MobileChat.desktop"
ASSETS = ("app.py", "chat.py", "voice_lab.py", "voice_alsa.py", "style.css", "org.manjaro.MobileChat.svg")
MEDIA = {"Music/Dawn-Check.flac": b"fLaC", "Pictures/Jade-Summit.png": b"\x89PNG\r\n\x1a\n",
         "Videos/Morning-Tide.webm": b"\x1aE\xdf\xa3"}
WEBKIT = {
    "org.gnome.Epiphany": """[Desktop Entry]
Type=Application
Name[km]=កម្មវិធី
Exec=epiphany %U
DBusActivatable=true
Actions=new-window;Incognito;
[Desktop Action new-window]
Exec=epiphany --new-window %U
[Desktop Action Incognito]
Exec=epiphany --incognito-mode %U
""",
    "org.gnome.Notes": """[Desktop Entry]
Type=Application
Exec=bijiben %u
Actions=new-note
[Desktop Action new-note]
Exec=bijiben --new-note
""",
}


def elf():
    """Inert AArch64 header and one load segment. No machine code."""
    data = bytearray(4096)
    data[:7] = b"\x7fELF\x02\x01\x01"
    struct.pack_into("<HHIQQ", data, 16, 2, 183, 1, 0x400100, 64)
    struct.pack_into("<HHH", data, 52, 64, 56, 2)
    struct.pack_into("<IIQQQQQQ", data, 64, 1, 5, 0, 0x400000, 0, 4096, 4096, 4096)
    return data


def write(path, data, mode=0o644):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    path.chmod(mode)


class SettingsTests(unittest.TestCase):
    def test_favorites_and_offline_defaults(self):
        favorites = ["org.gnome." + name + ".desktop" for name in ("Epiphany", "Nautilus", "Console", "Settings")]
        for enabled in (False, True):
            config = ConfigParser(interpolation=None)
            config.read_string(profile.settings(enabled))
            actual = literal_eval(config["sm.puri.phosh"]["favorites"])
            expected = [CHAT, favorites[0], favorites[1], favorites[3]] if enabled else favorites
            self.assertEqual(actual, expected)
            visible = literal_eval(config["sm.puri.phosh"]["force-adaptive"])
            self.assertEqual(len(set(visible)), len(visible))
            self.assertEqual(set(visible), {app + ".desktop" for app in profile.APPS}
                             | {"org.akita.Calls.desktop"} | ({CHAT} if enabled else set()))
            self.assertEqual(config["org.gnome.Epiphany"]["homepage-url"],
                             "'file:///usr/local/share/akita/start/index.html'")
            self.assertFalse(config.getboolean("org.gnome.Epiphany.web", "remember-passwords"))
            self.assertFalse(config.getboolean("org.gnome.system.location", "enabled"))
            self.assertTrue(config.getboolean("sm.puri.phoc", "scale-to-fit"))
            self.assertEqual(config["org.gnome.nautilus.preferences"]["click-policy"], "'single'")
        self.assertEqual(profile.settings(), profile.settings(False))

    def test_only_expected_webkit_programs_preserve_actions_and_localization(self):
        self.assertEqual(profile.WEBKIT, {"org.gnome.Epiphany": "epiphany", "org.gnome.Notes": "bijiben"})
        for name, text in WEBKIT.items():
            original = "# comment\n" + text
            result = profile.software_webkit(original, profile.WEBKIT[name])
            expected = original.replace("Exec=", "Exec=/usr/bin/env WEBKIT_DISABLE_COMPOSITING_MODE=1 ")
            self.assertEqual(result, expected.replace("DBusActivatable=true", "DBusActivatable=false").encode())

    def test_reject_missing_ambiguous_or_unexpected_commands(self):
        start = "[Desktop Entry]\n"
        action = "\n[Desktop Action new]\nExec=epiphany --new-window %U\n"
        for body in ("", "Exec=other", "Exec=epiphany-extra", "Exec=/usr/bin/epiphany",
                     "Exec=epiphany\nExec=epiphany", "Exec =other" + action, " Exec=other" + action,
                     "Name=No main command" + action, "Exec=epiphany\n[Desktop Action new]\nExec=other",
                     "Exec=epiphany\n[Other]\nExec=epiphany", "Exec=epiphany\nDBusActivatable =true"):
            with self.subTest(body=body), self.assertRaises(ValueError):
                profile.software_webkit(start + body, "epiphany")
        with self.assertRaises(ValueError):
            profile.software_webkit(start + "Exec=other", "other")


class Fixtures(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.base = Path(self.stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.stack.callback(os.umask, os.umask(0o022))
        self.stack.enter_context(redirect_stdout(io.StringIO()))
        self.run = self.stack.enter_context(patch.object(profile.subprocess, "run"))
        self.chown = self.stack.enter_context(patch.object(os, "chown"))
        self.fchown = self.stack.enter_context(patch.object(os, "fchown"))
        self.env = self.stack.enter_context(patch.dict(os.environ, {}, clear=True))
        self.source = self.base / "chat assets"
        self.binary = self.base / "fixture"
        self.samples = self.base / "samples"
        # Patch the actual runpy function namespace used by profile.stage.
        self.stack.enter_context(patch.dict(payload.inputs.__globals__, SOURCE=self.source))
        for name in (*ASSETS, CHAT, "identity", ".env", "synthetic_app.py"):
            write(self.source / name, name.encode())
        write(self.binary, elf(), 0o755)
        self.chat = {"AKITA_CHAT_BINARY": str(self.binary), "AKITA_CHAT_SHA256": sha256(elf()).hexdigest()}
        self.media = {"AKITA_SAMPLE_DIR": str(self.samples)}
        for name, header in MEDIA.items():
            write(self.samples / Path(name).name, header + b"sample")


class PayloadTests(Fixtures):
    def test_optional_inputs_are_independent_and_exact(self):
        chat = {Path("usr/local/bin/mm-chat"): bytes(elf()), Path("usr/share/applications") / CHAT: CHAT.encode()}
        chat.update({Path("usr/local/lib/akita/mm-chat") / name: name.encode() for name in ASSETS})
        samples = {Path("home/handset") / name: header + b"sample" for name, header in MEDIA.items()}
        self.assertEqual(payload.inputs({}), {})
        self.assertEqual(payload.inputs(self.chat), chat)
        self.assertEqual(payload.inputs(self.media), samples)
        self.assertEqual(payload.inputs(self.chat | self.media), chat | samples)
        self.assertEqual(payload.inputs(self.chat | {"AKITA_CHAT_SHA256": sha256(elf()).hexdigest().upper()}), chat)

    def test_require_both_binary_and_digest_and_check_the_architecture(self):
        for env in ({"AKITA_CHAT_BINARY": str(self.binary)}, {"AKITA_CHAT_SHA256": "a" * 64},
                    self.chat | {"AKITA_CHAT_BINARY": "relative"}, self.chat | {"AKITA_CHAT_SHA256": "bogus"},
                    self.chat | {"AKITA_CHAT_SHA256": "a" * 64}):
            with self.assertRaises(ValueError):
                payload.inputs(env)
        for offset, value in ((0, 0), (18, 62), (68, 4), (120, 3)):
            data = elf()
            data[offset] = value
            self.binary.write_bytes(data)
            with self.assertRaises(ValueError):
                payload.inputs(self.chat | {"AKITA_CHAT_SHA256": sha256(data).hexdigest()})

    def test_reject_binary_modes_links_and_size(self):
        for mode in (0o644, 0o775, 0o757):
            self.binary.chmod(mode)
            with self.subTest(mode=mode), self.assertRaises(ValueError):
                payload.inputs(self.chat)
        self.binary.chmod(0o755)
        for bit in (stat.S_ISUID, stat.S_ISGID):
            meta = SimpleNamespace(st_mode=stat.S_IFREG | 0o755 | bit, st_nlink=1, st_size=4096)
            with patch.object(os, "fstat", return_value=meta), self.assertRaises(ValueError):
                payload.inputs(self.chat)
        alias = self.base / "alias"
        alias.symlink_to(self.binary)
        with self.assertRaises(ValueError):
            payload.inputs(self.chat | {"AKITA_CHAT_BINARY": str(alias)})
        alias.unlink()
        os.link(self.binary, alias)
        with self.assertRaises(ValueError):
            payload.inputs(self.chat)
        alias.unlink()
        with self.binary.open("r+b") as stream:
            stream.truncate((64 << 20) + 1)
        with self.assertRaisesRegex(ValueError, "Unsafe input"):
            payload.inputs(self.chat)

    def test_reject_each_missing_asset_and_bad_launcher(self):
        for name in (*ASSETS, CHAT):
            path = self.source / name
            path.unlink()
            with self.subTest(name=name), self.assertRaises(OSError):
                payload.inputs(self.chat)
            write(path, name.encode())
        launcher = self.source / CHAT
        for data in (b"", bytes(4097)):
            launcher.write_bytes(data)
            with self.assertRaises(ValueError):
                payload.inputs(self.chat)
        launcher.unlink()
        launcher.symlink_to(self.source / "identity")
        with self.assertRaises(ValueError):
            payload.inputs(self.chat)

    def test_sample_directory_permissions_redirects_and_extra_files(self):
        self.samples.chmod(0o755)
        self.assertEqual(len(payload.inputs(self.media)), 3)
        for mode in (0o775, 0o757):
            self.samples.chmod(mode)
            with self.assertRaises(ValueError):
                payload.inputs(self.media)
        self.samples.chmod(0o700)
        alias = self.base / "alias"
        alias.symlink_to(self.samples)
        for value in ("samples", str(alias), str(self.binary)):
            with self.assertRaises(ValueError):
                payload.inputs({"AKITA_SAMPLE_DIR": value})
        (self.samples / "extra").touch()
        with self.assertRaises(ValueError):
            payload.inputs(self.media)

    def test_reject_missing_mislabeled_unsafe_and_oversized_media(self):
        for name, header in MEDIA.items():
            path = self.samples / Path(name).name
            path.unlink()
            with self.assertRaises(ValueError):
                payload.inputs(self.media)
            write(path, b"wrong")
            with self.assertRaises(ValueError):
                payload.inputs(self.media)
            write(path, header + b"sample", 0o664)
            with self.assertRaises(ValueError):
                payload.inputs(self.media)
            path.chmod(0o644)
        with path.open("r+b") as stream:
            stream.truncate((8 << 20) + 1)
        with self.assertRaises(ValueError):
            payload.inputs(self.media)
        path.unlink()
        path.symlink_to(self.binary)
        with self.assertRaises(ValueError):
            payload.inputs(self.media)


class StagingTests(Fixtures):
    def setUp(self):
        super().setUp()
        self.root = self.base / "root"
        self.home = self.root / "home/handset"
        self.launchers = self.root / "usr/share/applications"
        self.local = self.root / "usr/local/share/applications"
        self.marker = self.root / "etc/systemd/system/akita-access.service"
        write(self.marker, b"fixture")
        for item in profile.APPS:
            text = WEBKIT.get(item, "[Desktop Entry]\nType=Application\nExec=fixture\n")
            write(self.launchers / (item + ".desktop"), text.encode())
        for path in (self.home, self.local.parent, (self.root / profile.OVERRIDE).parent,
                     self.root / payload.EXE.parent, self.root / payload.LIB.parent):
            path.mkdir(parents=True)
        self.page = self.base / "start/index.html"
        write(self.page, b"<html>Fixture</html>")
        self.stack.enter_context(patch.object(profile, "__file__", str(self.base / "profile.py")))
        self.owners = {self.home: (1000, 1000)}
        original = Path.stat

        def fixture_owner(path, **kwargs):
            meta = original(path, **kwargs)
            if not path.is_relative_to(self.root):
                return meta
            uid, gid = self.owners.get(path, (0, 0))
            return os.stat_result((*meta[:4], uid, gid, *meta[6:]))

        self.stack.enter_context(patch.object(Path, "stat", fixture_owner))

    def snapshot(self):
        def entry(path):
            meta = path.lstat()
            data = path.readlink() if path.is_symlink() else path.read_bytes() if path.is_file() else None
            return meta.st_ino, meta.st_mode, data
        return {path: entry(path) for path in self.root.rglob("*")}

    def reject_before_writes(self):
        before = self.snapshot()
        with self.assertRaises((ValueError, OSError)):
            profile.stage(self.root)
        self.assertEqual(self.snapshot(), before)
        self.run.assert_not_called()
        self.chown.assert_not_called()
        self.fchown.assert_not_called()

    def check_stage(self, enabled):
        if enabled:
            self.env.update(self.chat | self.media)
        originals = {path: path.read_bytes() for path in self.launchers.iterdir()}
        profile.stage(self.root)
        for path, data in originals.items():
            self.assertEqual(path.read_bytes(), data)
        self.assertEqual({p.stem for p in self.local.iterdir()}, set(WEBKIT))
        for name, text in WEBKIT.items():
            path = self.local / (name + ".desktop")
            self.assertEqual(path.read_bytes(), profile.software_webkit(text, profile.WEBKIT[name]))
        self.assertEqual((self.root / profile.START).read_bytes(), self.page.read_bytes())
        self.assertEqual((self.root / profile.OVERRIDE).read_text(), profile.settings(enabled))
        self.assertEqual({p.name for p in self.home.iterdir()}, set(profile.FOLDERS))
        for folder in self.home.iterdir():
            self.assertEqual(stat.S_IMODE(folder.stat().st_mode), 0o700)
            self.chown.assert_any_call(folder, 1000, 1000)
        self.assertEqual(self.fchown.call_count, 3 if enabled else 0)
        for operation in self.fchown.call_args_list:
            self.assertEqual(operation.args[1:], (1000, 1000))
        self.assertEqual(self.run.call_args_list, [
            call(["chroot", str(self.root), "/usr/bin/glib-compile-schemas", "--strict",
                  "/usr/share/glib-2.0/schemas"], check=True),
            call(["chroot", str(self.root), "/usr/bin/usermod", "-aG", "feedbackd", "handset"], check=True),
        ])
        for name, data in payload.inputs(self.chat | self.media).items():
            path = self.root / name
            if enabled:
                self.assertEqual(path.read_bytes(), data)
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o755 if name == payload.EXE else 0o644)
            else:
                self.assertFalse(path.exists())
        before = self.snapshot()
        with self.assertRaises(ValueError):
            profile.stage(self.root)
        self.assertEqual(self.snapshot(), before)

    def test_defaults(self):
        self.check_stage(False)

    def test_chat_and_all_media(self):
        self.check_stage(True)

    def test_root_identity_service_marker_and_required_inputs(self):
        alias = self.base / "alias/root"
        alias.parent.mkdir()
        alias.symlink_to(self.root)
        for wrong in (self.base, alias, Path("relative/root")):
            with self.assertRaises(ValueError):
                profile.verify(wrong)
        for path in (self.marker, self.launchers / "org.gnome.Settings.desktop", self.page):
            original = path.read_bytes()
            path.unlink()
            self.reject_before_writes()
            write(path, original)
        self.marker.unlink()
        self.marker.symlink_to(self.page)
        self.reject_before_writes()

    def test_bad_launcher_and_aliases_rejected_before_staging(self):
        path = self.launchers / "org.gnome.Settings.desktop"
        for text in ("# [Desktop Entry]\n", "[Desktop Entry]\n[Desktop Entry]\n", "[Other]\n[Desktop Entry]"):
            path.write_text(text)
            self.reject_before_writes()
        path.unlink()
        path.symlink_to(self.launchers / "org.gnome.Console.desktop")
        self.reject_before_writes()
        path.unlink()
        write(path, b"[Desktop Entry]\nExec=fixture\n")
        notes = self.launchers / "org.gnome.Notes.desktop"
        notes.write_text(WEBKIT["org.gnome.Notes"].replace("bijiben --new-note", "other"))
        self.reject_before_writes()

    def test_desktop_home_and_payload_collisions_are_non_destructive(self):
        self.env.update(self.chat | self.media)
        for path in (self.root / profile.OVERRIDE, self.root / "usr/local/share/akita",
                     self.local / "org.gnome.Notes.desktop", self.home / "Videos",
                     self.root / payload.LIB, self.root / payload.EXE, self.root / payload.LAUNCHER):
            with self.subTest(destination=path.name):
                write(path, b"existing")
                self.reject_before_writes()
                path.unlink()
                path.symlink_to(self.base / "missing")
                self.reject_before_writes()
                path.unlink()
        self.local.rmdir()
        self.local.symlink_to(self.source)
        self.reject_before_writes()
        self.assertFalse((self.source / "org.gnome.Notes.desktop").exists())

    def test_require_correct_user_and_protected_system_destinations(self):
        for owner in ((0, 1000), (1000, 0)):
            self.owners[self.home] = owner
            self.reject_before_writes()
        self.owners[self.home] = (1000, 1000)
        self.env.update(self.chat)
        parent = self.root / payload.EXE.parent
        self.owners[parent] = (1000, 1000)
        self.reject_before_writes()
        del self.owners[parent]
        parent.chmod(0o775)
        self.reject_before_writes()
        parent.rmdir()
        parent.symlink_to(self.source)
        self.reject_before_writes()
        self.assertFalse((self.source / "mm-chat").exists())

    def test_reject_partial_extra_and_redirected_payloads(self):
        files = payload.inputs(self.chat | self.media)
        for name in profile.FOLDERS:
            (self.home / name).mkdir(mode=0o700)
        before = self.snapshot()
        for omitted in files:
            partial = files.copy()
            partial.pop(omitted)
            with self.assertRaises(ValueError):
                payload.install(self.root, partial)
        with self.assertRaises(ValueError):
            payload.install(self.root, files | {Path("identity"): b"extra"})
        self.assertEqual(self.snapshot(), before)
        movies = self.home / "Videos"
        movies.rmdir()
        movies.symlink_to(self.source)
        with self.assertRaises(ValueError):
            payload.install(self.root, files)
        self.assertFalse((self.root / payload.EXE).exists())
        self.assertFalse((self.source / "Morning-Tide.webm").exists())


if __name__ == "__main__":
    unittest.main()
