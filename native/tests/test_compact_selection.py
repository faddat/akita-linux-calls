# SPDX-License-Identifier: GPL-2.0-only
"""Only private local fixtures. Ownership and privileged modes are simulated."""

from contextlib import ExitStack
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
import os
from pathlib import Path
import stat
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch


COMPACT = Path(__file__).resolve().parents[1] / "compact"
spec = spec_from_file_location("compact_root", COMPACT / "select_root.py")
select = module_from_spec(spec)
spec.loader.exec_module(select)

HEADER = b"# GdkPixbuf Image Loader Modules file\n# fixture\n\n"
OTHER = b'"/usr/lib/gdk-pixbuf-2.0/2.10.0/loaders/other.so"\n"other" 0\n\n'
SVG = (f'"/{select.SVG}"\n'.encode() + b'"svg" 6 "gdk-pixbuf"\n'
       b'"image/svg+xml" ""\n"svg" "svgz" ""\n" <svg" " " 100\n\n')
SHADOW = b"root:*:20000:0:99999:7:::\nhandset:!:20010:0:99999:7:::\n"
GSHADOW = b"root:::\nhandset:!::\nvideo:*::handset\n"
LOCKED = b"root:!:20000:0:99999:7:::\nhandset:!:20010:0:99999:7:::\n"


class ManifestTests(unittest.TestCase):
    def test_exact_list_and_exclusions(self):
        raw = select.LIST.read_bytes()
        self.assertEqual(sha256(raw).hexdigest(), "df657c0fe8fcafa10e7f66244af3366a6807079ed11e53a971be63792d559920")
        names = select.manifest()
        self.assertEqual(len(names), 3452)
        self.assertEqual(set(raw.decode("ascii").splitlines()) - set(names), select.OMIT)
        self.assertEqual(sum(name.endswith(".ko") for name in names), 11)
        self.assertTrue(all(name.startswith(select.MODULES + "/") for name in names if name.endswith(".ko")))
        self.assertTrue(set(select.LINKS) | select.NEEDED <= set(names))
        self.assertEqual([n for n in names if "\\" in n], [
            r"usr/lib/systemd/system/system-systemd\x2dcryptsetup.slice",
            r"usr/lib/systemd/system/system-systemd\x2dveritysetup.slice",
        ])
        for name in names:
            self.assertFalse(name.startswith(("home/handset/", "etc/ssh/", "run/", "root/",
                                             "usr/lib/firmware/", "etc/NetworkManager/")))
            self.assertNotIn("akita-access", name)
            self.assertNotIn("iroh", name)
            self.assertNotIn("/ufs/", name)
            self.assertNotIn("authorized_keys", name)
        select.path_tree(names)

    def test_modified_file_and_symlink_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "list"
            path.write_bytes(select.LIST.read_bytes().replace(b"usr/bin/bash", b"usr/bin/fake"))
            with patch.object(select, "LIST", path):
                with self.assertRaises(ValueError):
                    select.manifest()
                path.unlink()
                path.symlink_to(COMPACT / "seat4.list")
                with self.assertRaises(OSError):
                    select.manifest()

    def test_literal_names_and_parent_closure(self):
        for bad in (["/etc"], [".."], ["."], [""], ["a", "a"], ["a/b"], ["a", "a/.."],
                    ["a", "a//b"], ["a", "a/"], ["a", "a/."], [r"a\x2fetc"],
                    ["a\nb"], ["a\0b"], ["a b"]):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                select.path_tree(bad)
        self.assertEqual(select.path_tree(["a", r"a/a\x2db"]), {"a": {r"a\x2db": {}}})

    def test_shadow_locks_strip_material_and_keep_other_fields(self):
        for old in (b"*", b"!", b"!!", b"!locked-value"):
            self.assertEqual(select.lock_accounts(SHADOW.replace(b"*", old), True), LOCKED)
        self.assertEqual(select.lock_accounts(GSHADOW, False), b"root:!::\nhandset:!::\nvideo:!::handset\n")
        for bad in (SHADOW[:-1], SHADOW.replace(b"root:", b""), SHADOW.replace(b"*", b""),
                    SHADOW.replace(b"handset:!", b"handset:unlocked"), SHADOW + SHADOW,
                    SHADOW.replace(b":0:", b":0:\0"), b"root:!:\n", b""):
            with self.assertRaises(ValueError):
                select.lock_accounts(bad, True)

    def test_svg_cache_preserves_header_and_exact_final_block(self):
        self.assertEqual(select.svg_cache(HEADER + OTHER + SVG), HEADER + SVG)
        self.assertEqual(select.svg_cache(HEADER + SVG), HEADER + SVG)
        for bad in (HEADER + OTHER, HEADER + SVG + OTHER, SVG + SVG, b"text\n" + SVG,
                    SVG.replace(b'"svg" 6', b'"other" 6'), SVG.replace(b"image/svg+xml", b"other")):
            with self.assertRaises(ValueError):
                select.svg_cache(bad)


class SelectionTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.parent = Path(self.stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.src = self.parent / "source tree"
        self.src.mkdir()
        self.src.chmod(0o755)
        self.dest = self.parent / "result"
        self.owner = {}
        self.modes = {}
        self.os = SimpleNamespace(**vars(os))
        self.os.geteuid = lambda: 0
        self.os.stat = lambda *a, **k: self.metadata(os.stat(*a, **k))
        self.os.fstat = lambda fd: self.metadata(os.fstat(fd))
        self.os.fchown = lambda fd, u, g: self.owner.update({os.fstat(fd).st_ino: (u, g)})
        self.os.chown = lambda name, u, g, **kw: self.owner.update({os.stat(name, **kw).st_ino: (u, g)})
        self.os.fchmod = self.set_mode
        self.stack.enter_context(patch.object(select, "os", self.os))
        self.stack.enter_context(patch.object(select, "sys", SimpleNamespace(platform="linux", version_info=(3, 11))))
        self.paths = {
            "bin": Path("usr/bin"), "etc/os-release": Path("../usr/lib/os-release"),
            "usr/lib/os-release": b'NAME="Fixture"\nID=manjaro-arm\n',
            "etc/ssh": None, "run": None, "root": None, "home/handset": None,
            "usr/local/lib/akita": None, "etc/systemd/system/multi-user.target.wants": None,
            "etc/machine-id": b"", "etc/resolv.conf": b"",
            "etc/passwd": b"root:x:0:0::/root:/bin/sh\nhandset:x:1000:1000::/home/handset:/bin/bash\n",
            "etc/shadow": SHADOW, "etc/gshadow": GSHADOW,
            select.CACHE: HEADER + OTHER + SVG, select.SVG: b"loader",
            "usr/lib/libstdc++.so.6.0.30": b"library including debug material",
            r"usr/lib/systemd/system/system-systemd\x2dcryptsetup.slice": b"literal",
            **{name: Path(target) for name, target in select.LINKS.items()},
            **{name: b"fixture" for name in select.SETID},
        }
        for name, data in self.paths.items():
            path = self.src / name
            path.parent.mkdir(parents=True, exist_ok=True)
            if data is None:
                path.mkdir()
            elif isinstance(data, Path):
                path.symlink_to(data)
            else:
                path.write_bytes(data)
                path.chmod(0o644)
                if name in select.SETID:
                    self.modes[path.lstat().st_ino] = select.SETID[name]
        home = self.src / "home/handset"
        home.chmod(0o700)
        self.owner[home.stat().st_ino] = (1000, 1000)
        self.selected = sorted(str(path.relative_to(self.src)) for path in self.src.rglob("*"))
        self.stack.enter_context(patch.object(select, "manifest", return_value=self.selected))

    def metadata(self, actual):
        ino = actual.st_ino
        uid, gid = self.owner.get(ino, (0, 0))
        return SimpleNamespace(st_uid=uid, st_gid=gid, st_dev=actual.st_dev, st_ino=ino,
                               st_size=actual.st_size, st_atime_ns=actual.st_atime_ns,
                               st_mtime_ns=actual.st_mtime_ns,
                               st_mode=stat.S_IFMT(actual.st_mode) | self.modes.get(ino, stat.S_IMODE(actual.st_mode)))

    def set_mode(self, fd, mode):
        self.modes[os.fstat(fd).st_ino] = mode
        os.fchmod(fd, mode & 0o777)

    def reject(self):
        with self.assertRaises((OSError, ValueError)):
            select.select_root(self.src, self.dest)
        self.assertFalse(os.path.lexists(self.dest))

    def test_exact_selection_preserves_links_owners_modes_and_times(self):
        for name in ("run/extra", "etc/ssh/extra", "home/handset/extra", "usr/bin/sshd"):
            (self.src / name).write_bytes(b"excluded")
        for path in (self.src, self.src / "usr", self.src / "etc/shadow", self.src / "etc/os-release"):
            os.utime(path, ns=(1600000000000000000, 1610000000000000000), follow_symlinks=False)
        self.assertEqual(select.select_root(self.src, self.dest), len(self.selected))
        self.assertEqual(sorted(str(p.relative_to(self.dest)) for p in self.dest.rglob("*")), self.selected)
        self.assertEqual((self.src / "etc/shadow").read_bytes(), SHADOW)
        self.assertEqual((self.src / select.CACHE).read_bytes(), HEADER + OTHER + SVG)
        for name in [".", *self.selected]:
            old, new = self.src / name, self.dest / name
            left = self.metadata(old.lstat())
            right = self.metadata(new.lstat())
            with self.subTest(name=name):
                self.assertNotEqual(left.st_ino, right.st_ino)
                self.assertEqual((left.st_uid, left.st_gid, left.st_mode, left.st_mtime_ns),
                                 (right.st_uid, right.st_gid, right.st_mode, right.st_mtime_ns))
                if old.is_symlink():
                    self.assertEqual(new.readlink(), old.readlink())
                elif old.is_file():
                    self.assertEqual(new.read_bytes(), select.prepare(name, old.read_bytes()))

    def test_linux_root_and_private_parent_required(self):
        with patch.object(select.sys, "platform", "darwin"):
            self.reject()
        with patch.object(select.sys, "version_info", (3, 10)):
            self.reject()
        with patch.object(self.os, "geteuid", return_value=1000):
            self.reject()
        self.parent.chmod(0o755)
        self.reject()
        self.parent.chmod(0o700)
        self.owner[self.parent.stat().st_ino] = (1000, 1000)
        self.reject()

    def test_never_reuse_delete_or_overlap_an_existing_tree(self):
        self.dest.mkdir()
        marker = self.dest / "keep"
        marker.write_bytes(b"original")
        with self.assertRaises(FileExistsError):
            select.select_root(self.src, self.dest)
        self.assertEqual(marker.read_bytes(), b"original")
        alias = self.parent / "alias"
        alias.symlink_to(self.dest)
        with self.assertRaises(FileExistsError):
            select.select_root(self.src, alias)
        self.assertTrue(alias.is_symlink())
        for target in (self.src, self.src / "nested", self.parent, alias / "nested",
                       self.src / ".." / "sibling", Path("/" + str(self.dest))):
            with self.assertRaises((OSError, ValueError)):
                select.select_root(self.src, target)
        self.assertFalse((self.dest / "nested").exists())

    def test_no_traversal_through_source_or_destination_links(self):
        alias = self.parent / "alias"
        alias.symlink_to(self.src)
        with self.assertRaises(OSError):
            select.select_root(alias, self.dest)
        outside = self.parent / "outside"
        (self.src / "etc").rename(outside)
        (self.src / "etc").symlink_to(outside)
        self.reject()
        self.assertEqual((outside / "shadow").read_bytes(), SHADOW)

    def test_empty_directories_for_later_stages_cannot_be_links(self):
        for name in ("usr/local/lib/akita", "etc/systemd/system/multi-user.target.wants"):
            path = self.src / name
            path.rmdir()
            path.symlink_to(self.parent)
            self.reject()
            path.unlink()
            path.mkdir()

    def test_require_actual_masks_locked_shadow_and_empty_identity(self):
        mask = self.src / "etc/systemd/system/sshd.service"
        mask.unlink()
        mask.symlink_to("/other")
        self.reject()
        mask.unlink()
        mask.symlink_to("/dev/null")
        for name, data in (("etc/machine-id", b"stale"), ("etc/shadow", SHADOW.replace(b"*", b"")),
                           ("usr/lib/os-release", b"ID=other\n"), (select.CACHE, HEADER + OTHER)):
            path = self.src / name
            path.write_bytes(data)
            self.reject()
            path.write_bytes(self.paths[name])

    def test_reject_bad_setid_home_owner_special_files_and_missing_entries(self):
        home = self.src / "home/handset"
        self.owner[home.stat().st_ino] = (0, 0)
        self.reject()
        self.owner[home.stat().st_ino] = (1000, 1000)
        self.modes[(self.src / "usr/bin/passwd").stat().st_ino] = 0o755
        self.reject()
        self.modes[(self.src / "usr/bin/passwd").stat().st_ino] = 0o4755
        extra = self.src / "usr/bin/unknown"
        self.selected.append("usr/bin/unknown")
        extra.touch()
        self.modes[extra.stat().st_ino] = 0o4755
        self.reject()
        extra.unlink()
        os.mkfifo(extra)
        self.reject()
        extra.unlink()
        self.reject()


if __name__ == "__main__":
    unittest.main()
