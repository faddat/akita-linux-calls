# SPDX-License-Identifier: GPL-2.0-only
"""Synthetic Android inputs, an inert ELF and a fake SquashFS compressor."""
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
from io import BytesIO, StringIO
import os
from pathlib import Path
import stat
import struct
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import zipfile


SIM = Path(__file__).resolve().parents[1] / "compact/wlan/sim"
spec = spec_from_file_location("wlab_addon", SIM / "build_art.py")
addon = module_from_spec(spec)
spec.loader.exec_module(addon)
NATIVE = b"\x7fELF\x02\x01\x01" + bytes(9) + b"\x03\x00\xb7\x00" + bytes(80)


def private_dir(path):
    # mkdir(parents=True) uses the ambient umask for intermediate folders.
    # The packager intentionally refuses group-writable runtime paths.
    if not path.exists():
        private_dir(path.parent)
        path.mkdir(mode=0o700)


def put(path, data, mode=0o400):
    private_dir(path.parent)
    path.unlink(missing_ok=True)
    path.write_bytes(data)
    path.chmod(mode)
    return path


def zipped(entries):
    out = BytesIO()
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as z:
        for name, data in entries.items():
            z.writestr(name, data)
    return out.getvalue()


def dex(class_idx=1):
    # Keep the JavaPeer descriptor even if an unrelated class is defined.
    data = bytearray(160)
    data[:8] = b"dex\n040\0"
    for idx, name in enumerate((b"Lfixture/Other;", b"Lorg/manjaro/mobile/chat/JavaPeer;")):
        struct.pack_into("<I", data, 112 + idx*4, len(data))
        data.extend(bytes([len(name)]) + name + b"\0")
    struct.pack_into("<III", data, 32, len(data), 112, 0x12345678)
    struct.pack_into("<IIII", data, 56, 2, 112, 2, 120)
    struct.pack_into("<II", data, 96, 1, 128)
    struct.pack_into("<III", data, 120, 0, 1, class_idx)
    return bytes(data)


def parse_newc(data, test):
    test.assertEqual(len(data) % 512, 0)
    pos, result = 0, {}
    while True:
        test.assertEqual(data[pos:pos+6], b"070701")
        fields = [int(data[pos+i:pos+i+8], 16) for i in range(6, 110, 8)]
        mode, uid, gid, count = fields[1:5]
        test.assertEqual((uid, gid, count), (0, 0, 1))
        size, length = fields[6], fields[11]
        pos += 110
        name = data[pos:pos+length-1].decode("ascii")
        test.assertEqual(data[pos+length-1], 0)
        pos = (pos + length + 3) & ~3
        if name == "TRAILER!!!":
            test.assertFalse(mode or size or any(data[pos:]))
            return result
        test.assertNotIn(name, result)
        result[name] = (mode, data[pos:pos+size])
        pos = (pos + size + 3) & ~3


class AddonTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.parent = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.root = self.parent / "runtime"
        self.root.mkdir(mode=0o700)
        self.out = self.parent / "bundle"
        self.runner = put(self.parent / "run.py", b"raise RuntimeError('must never execute')\n")
        stack.enter_context(patch.object(addon, "RUNNER", self.runner))
        self.host = stack.enter_context(patch.object(addon.base, "builder_release", return_value="fixture"))
        self.run = Mock(side_effect=self.compress)
        stack.enter_context(patch.object(addon, "subprocess", SimpleNamespace(
            run=self.run, DEVNULL=subprocess.DEVNULL)))
        for name in addon.APEX | addon.SYSTEM:
            private_dir(self.root / name)
        for name in addon.CONFIG | addon.BOOT | addon.LINKER:
            put(self.root / name, b"runtime")
        for name in addon.BINARIES:
            put(self.root / name, b"simulated", 0o500)
        put(self.root / "apex/com.android.runtime/lib64/bionic/libc.so", b"libc")
        put(self.root / "system/lib64/libunwindstack.so", b"stack")
        self.links = {
            "bin": "system/bin", "etc": "system/etc",
            "system/lib64/libc.so": "../../apex/com.android.runtime/lib64/bionic/libc.so",
            "apex/com.android.runtime/lib64/libunwindstack.so": "../../../system/lib64/libunwindstack.so",
            "system/bin/linker64": "../../apex/com.android.runtime/bin/linker64",
        }
        for name, target in self.links.items():
            (self.root / name).symlink_to(target)
        self.app = self.root / addon.APP
        self.native = put(self.app / "lib/libmobile_chat.so", NATIVE)
        self.apk = put(self.app / "app.apk", zipped({"AndroidManifest.xml": b"fixture",
                       "classes.dex": b"fixture", addon.LIBRARY: NATIVE}))
        self.jar = put(self.app / "art-peer.jar", zipped({"classes.dex": dex()}))
        self.apk_hash = sha256(self.apk.read_bytes()).hexdigest()
        self.jar_hash = sha256(self.jar.read_bytes()).hexdigest()
        self.image = bytearray(4096)
        self.image[:4] = b"hsqs"
        struct.pack_into("<HH", self.image, 28, 4, 0)
        struct.pack_into("<Q", self.image, 40, 3840)
        self.baseline = set(self.parent.iterdir())

    def compress(self, command, **kw):
        self.assertEqual(command[:3], ["/usr/bin/mksquashfs", "tree", "android.sqfs"])
        for flag in ("-all-root", "-noappend", "-no-xattrs", "-no-exports"):
            self.assertIn(flag, command)
        self.assertEqual(command[command.index("-comp") + 1], "gzip")
        self.assertEqual(command[command.index("-mem") + 1], "80M")
        self.assertEqual(set(kw["env"]), {"LC_ALL", "PATH"})
        self.assertEqual([kw[name] for name in ("stdin", "stdout", "stderr")], [subprocess.DEVNULL]*3)
        self.assertTrue(kw["check"] and not kw.get("shell") and 0 < kw["timeout"] <= 300)
        work = kw["cwd"]
        self.assertEqual(work.parent, self.parent)
        self.assertEqual(stat.S_IMODE(work.stat().st_mode), 0o700)
        tree = work / "tree"
        self.staged = {}
        for path in (tree, *tree.rglob("*")):
            name = str(path.relative_to(tree))
            if path.is_symlink():
                self.assertIn(tree, path.resolve(strict=True).parents)
                self.staged[name] = os.readlink(path)
            elif path.is_dir():
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o755)
                self.staged[name] = None
            else:
                mode = 0o755 if name in addon.BINARIES else 0o644
                self.assertEqual(path.stat().st_mode, stat.S_IFREG | mode)
                self.staged[name] = path.read_bytes()
        put(work / "android.sqfs", self.image, 0o600)

    def build(self):
        addon.build(self.root, self.out, self.apk_hash, self.jar_hash)

    def refuse(self):
        before = set(self.parent.iterdir())
        with self.assertRaises((ValueError, OSError, RuntimeError, zipfile.BadZipFile, subprocess.SubprocessError)):
            self.build()
        self.assertEqual(set(self.parent.iterdir()), before)
        self.assertFalse(os.path.lexists(self.out))

    def test_only_selected_runtime_and_three_records(self):
        for name in ("mm-chat", "art-test/identity", "cli-test/identity", "tmp/log", "unexpected"):
            put(self.app / name, b"excluded")
        for name in ("dev/fake", "vendor/other", "data/dalvik-cache/state", "home/user/key",
                     "system/unselected/secret", "apex/other/lib64/other.so", "run/wlab-peer/id"):
            put(self.root / name, b"excluded")
        self.build()
        self.host.assert_called_once_with()
        self.run.assert_called_once()
        self.assertEqual(set(self.parent.iterdir()), self.baseline | {self.out})
        self.assertEqual(stat.S_IMODE(self.out.stat().st_mode), 0o700)
        self.assertEqual({p.name for p in self.out.iterdir()}, {"android.cpio", "SHA256SUMS"})
        for path in self.out.iterdir():
            self.assertEqual((path.lstat().st_mode, path.stat().st_nlink), (0o100600, 1))
        archive = (self.out / "android.cpio").read_bytes()
        self.assertEqual((self.out / "SHA256SUMS").read_bytes(),
                         (sha256(archive).hexdigest() + "  android.cpio\n").encode())
        expected = {name: (0o40755, b"") for name in addon.base.DIRS}
        expected.update({
            "android.sqfs": (0o100600, self.image),
            "etc/wlab-art.sha256": (0o100644, (sha256(self.image).hexdigest() + "  /run/demo/android.sqfs\n").encode()),
            "opt/wlab/art_test.py": (0o100644, self.runner.read_bytes()),
        })
        self.assertEqual(parse_newc(archive, self), expected)
        self.assertNotIn(b"excluded", self.staged.values())
        for name, target in self.links.items():
            self.assertEqual(self.staged[name], target)
        for name in ("dev", "sys", "proc", "run/wlab-peer", "mnt/expand", "odm", "product", "vendor",
                     "system_ext", "data/local/tmp/mm/tmp", "data/dalvik-cache"):
            self.assertIsNone(self.staged[name])
            self.assertFalse(any(other.startswith(name + "/") for other in self.staged))
        records = {name: data for name, data in self.staged.items() if name.startswith("data/") and data}
        self.assertEqual(records, {str(p.relative_to(self.root)): p.read_bytes()
                                   for p in (self.apk, self.jar, self.native)})

    def test_hashes_exact_native_payload_and_jar_required(self):
        for field in ("apk_hash", "jar_hash"):
            with patch.object(self, field, "f"*64):
                self.refuse()
        put(self.native, NATIVE + b"different")
        self.refuse()
        put(self.native, NATIVE)
        put(self.apk, zipped({"AndroidManifest.xml": b"fixture", "classes.dex": b"fixture",
                              "lib/x86_64/libmobile_chat.so": NATIVE}))
        self.apk_hash = sha256(self.apk.read_bytes()).hexdigest()
        self.refuse()
        self.run.assert_not_called()

    def test_only_java_peer_may_be_defined(self):
        malformed = bytearray(dex())
        struct.pack_into("<I", malformed, 96, 2)
        for name, content in (
            ("different class with expected string present", {"classes.dex": dex(0)}),
            ("invalid class index", {"classes.dex": dex(2)}),
            ("multiple class defs", {"classes.dex": malformed}),
            ("no dex header", {"classes.dex": bytes(96) + b"\x01\0\0\0" + addon.CLASS + b"\0"}),
            ("extra dex", {"classes.dex": dex(), "classes2.dex": dex()}),
            ("truncated file", {"classes.dex": dex()[:-2]}),
            ("oversize dex", {"classes.dex": bytes(32768)}),
        ):
            with self.subTest(name=name):
                put(self.jar, zipped(content))
                self.jar_hash = sha256(self.jar.read_bytes()).hexdigest()
                self.refuse()
        self.run.assert_not_called()

    def test_app_modes_hardlinks_and_aliases(self):
        self.jar.chmod(0o644)
        self.refuse()
        self.jar.chmod(0o400)
        alias = self.parent / "other"
        os.link(self.native, alias)
        self.refuse()
        self.native.unlink()
        self.native.symlink_to(alias)
        self.refuse()
        self.run.assert_not_called()

    def test_no_absolute_dangling_cyclic_or_escaping_runtime_links(self):
        path = self.root / "system/lib64/libc.so"
        outside = put(self.parent / "sentinel", b"outside")
        for target in (str(outside), "../../../sentinel", "../../home/key", "not-present.so",
                       "libc.so", "other/../libc.so", "../../system/bin/../lib64/libc.so"):
            with self.subTest(target=target):
                path.unlink()
                path.symlink_to(target)
                self.refuse()
        self.assertEqual(outside.read_bytes(), b"outside")
        self.run.assert_not_called()

    def test_runtime_state_and_unsafe_file_types_are_refused(self):
        for name in ("system/lib64/identity", "system/etc/unrelated.log",
                     "system/etc/.hidden", "apex/com.android.art/bin/mm-chat"):
            path = put(self.root / name, b"unrelated")
            self.refuse()
            path.unlink()
        fifo = self.root / "system/lib64/fixture.so"
        os.mkfifo(fifo, 0o600)
        self.refuse()
        fifo.unlink()
        put(self.root / "linkerconfig/ld.config.txt", b"private=/home/owner")
        self.refuse()
        self.run.assert_not_called()

    def test_wrong_exec_bits_missing_runtime_and_swapped_source(self):
        runtime = self.root / "apex/com.android.art/bin/dalvikvm64"
        runtime.chmod(0o400)
        self.refuse()
        runtime.chmod(0o500)
        alias = self.root / "etc"
        alias.unlink()
        alias.symlink_to("system/bin")
        self.refuse()
        alias.unlink()
        alias.symlink_to("system/etc")
        (self.root / "apex/com.android.art/javalib/core-oj.jar").unlink()
        self.refuse()
        self.run.assert_not_called()

    def test_destination_and_input_boundaries(self):
        self.root.chmod(0o755)
        self.refuse()
        self.root.chmod(0o700)
        with patch.object(self, "out", self.root / "bundle"):
            self.refuse()
        self.out.mkdir()
        existing = put(self.out / "existing", b"untouched")
        with self.assertRaises(ValueError):
            self.build()
        self.assertEqual(existing.read_bytes(), b"untouched")
        self.run.assert_not_called()

    def test_group_writable_runtime_parents_are_refused(self):
        for name in ("system", "apex", "linkerconfig", "apex/com.android.runtime/lib64"):
            with self.subTest(name=name):
                directory = self.root / name
                directory.chmod(0o770)
                try:
                    self.refuse()
                finally:
                    directory.chmod(0o700)
        self.run.assert_not_called()

    def test_builder_guard_and_compressor_failure_leave_no_output(self):
        self.host.side_effect = ValueError
        self.refuse()
        self.run.assert_not_called()
        self.host.side_effect = None
        self.run.side_effect = subprocess.CalledProcessError(1, ["fake"])
        self.refuse()
        self.run.side_effect = self.compress
        self.image[:4] = b"bad!"
        self.refuse()
        self.image[:4] = b"hsqs"
        with patch.object(addon.base, "newc", side_effect=ValueError):
            self.refuse()

    def test_cli_does_not_expose_paths_or_hashes(self):
        args = [str(self.root), str(self.out), "--apk-sha256", self.apk_hash, "--jar-sha256", "wrong"]
        for argv in (args, ["--test-only-private-path"]):
            errors, output = StringIO(), StringIO()
            with redirect_stdout(output), redirect_stderr(errors):
                self.assertEqual(addon.main(argv), 1)
            self.assertEqual(output.getvalue(), "")
            self.assertEqual(errors.getvalue(), "Offline Android simulation build refused.\n")
        self.run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
