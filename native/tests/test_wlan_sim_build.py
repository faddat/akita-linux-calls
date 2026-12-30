# SPDX-License-Identifier: GPL-2.0-only
"""Offline simulation builder checks with synthetic files and a fake modprobe."""
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
from io import StringIO
import lzma
import os
from pathlib import Path
import stat
import struct
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

SIM = Path(__file__).resolve().parents[1] / "compact/wlan/sim"
spec = spec_from_file_location("wlan_builder", SIM / "build.py")
builder = module_from_spec(spec)
spec.loader.exec_module(builder)
RELEASE = "6.12.1+deb13-arm64"


def put(path, data, mode=0o644):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    path.chmod(mode)
    return path


def elf(*names, static=False, program=False):
    """A miniature, non-runnable ELF with its string table at a nonzero VA."""
    data = bytearray(1024)
    data[:7] = b"\x7fELF\x02\x01\x01"
    base = 0x400000
    struct.pack_into("<HHIQQ", data, 16, 3, 183, 1, base+0x300, 64)
    struct.pack_into("<HHH", data, 52, 64, 56, 1 + (not static) + program)

    def ph(n, tag, pos, size):
        struct.pack_into("<IIQQQQQQ", data, 64 + 56*n, tag, 5, pos, base+pos, 0, size, size, 8)

    ph(0, 1, 0, len(data))
    if not static:
        strings = bytearray(b"\0")
        entries = []
        for name in names:
            entries.append((1, len(strings)))
            strings.extend(name.encode() + b"\0")
        entries.extend([(5, base+640), (10, len(strings)), (0, 0)])
        data[640:640+len(strings)] = strings
        for index, pair in enumerate(entries):
            struct.pack_into("<QQ", data, 384+index*16, *pair)
        ph(1, 2, 384, len(entries)*16)
    if program:
        interp = b"/lib/ld-linux-aarch64.so.1\0"
        data[256:256+len(interp)] = interp
        ph(2, 3, 256, len(interp))
    return bytes(data)


def archive(data, test):
    """Read newc independently, including every alignment byte and metadata field."""
    test.assertEqual(len(data) % 512, 0)
    pos, files, inodes = 0, {}, set()
    while True:
        test.assertEqual(data[pos:pos+6], b"070701")
        fields = [int(data[pos+i:pos+i+8], 16) for i in range(6, 110, 8)]
        ino, mode, uid, gid, links, mtime, size, _, _, rmaj, rmin, n, checksum = fields
        test.assertEqual((uid, gid, links, mtime, rmaj, rmin, checksum), (0, 0, 1, 0, 0, 0, 0))
        test.assertNotIn(ino, inodes)
        inodes.add(ino)
        pos += 110
        test.assertEqual(data[pos+n-1], 0)
        name = data[pos:pos+n-1].decode("ascii")
        test.assertNotIn(name, files)
        pos += n
        test.assertFalse(any(data[pos:pos+(-pos % 4)]))
        pos += -pos % 4
        if name == "TRAILER!!!":
            test.assertEqual((mode, size), (0, 0))
            test.assertLess(len(data)-pos, 512)
            test.assertFalse(any(data[pos:]))
            return files
        test.assertFalse(name.startswith("/") or ".." in Path(name).parts)
        if "/" in name:
            test.assertEqual(files[str(Path(name).parent)], (0o40755, b""))
        files[name] = (mode, data[pos:pos+size])
        pos += size
        test.assertFalse(any(data[pos:pos+(-pos % 4)]))
        pos += -pos % 4


class BuilderTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        parent = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.src = parent / "repo/native/compact/wlan/sim"
        self.out = parent / "bundle"
        self.host = parent / "debian"
        self.tools = parent / "extracted"
        for key, value in (("SYSTEM", self.host), ("REPO", parent / "repo"), ("HERE", self.src)):
            stack.enter_context(patch.object(builder, key, value))
        self.release = stack.enter_context(patch.object(builder, "builder_release", return_value=RELEASE))
        self.run = Mock(side_effect=self.modprobe)
        stack.enter_context(patch.object(builder, "subprocess", SimpleNamespace(
            run=self.run, PIPE=subprocess.PIPE, DEVNULL=subprocess.DEVNULL)))
        root = bytearray(8192)
        root[:4] = b"hsqs"
        struct.pack_into("<HH", root, 28, 4, 0)
        struct.pack_into("<Q", root, 40, 8123)
        self.root = put(parent / "private-input.sqfs", root, 0o600)
        self.digest = sha256(root).hexdigest()
        self.image = bytes(56) + b"ARM\x64" + bytes(4) + b"Linux version " + RELEASE.encode() + b" fixture"
        self.kernel = put(self.host / "boot" / ("vmlinuz-" + RELEASE), self.image)
        self.busy = put(self.host / "usr/bin/busybox", elf(static=True), 0o755)
        (self.host / "lib").symlink_to("usr/lib")
        self.lib = self.host / "usr/lib/aarch64-linux-gnu"
        put(self.lib / "ld-linux-aarch64.so.1", elf(), 0o755)
        put(self.lib / "libc.so.6", elf("ld-linux-aarch64.so.1"))
        put(self.lib / "libnl.so.1", b"must prefer the extracted library")
        self.tools.mkdir(mode=0o755)
        (self.tools / "usr/lib/aarch64-linux-gnu").mkdir(parents=True)
        self.link = self.tools / "usr/lib/aarch64-linux-gnu/libnl.so.1"
        self.actual = put(self.link.parent / "libnl.so.1.2", elf("libc.so.6"))
        self.link.symlink_to("libnl.so.1.2")
        for name in ("hostapd", "dnsmasq", "iw"):
            put(self.tools / "usr/sbin" / name, elf("libnl.so.1", program=True), 0o755)
        put(self.tools / "usr/sbin/unrelated", b"never pack")
        put(self.src / "init", b"#!/bin/busybox sh\n")
        for name in builder.UNITS:
            put(self.src / "units" / name, b"[Unit]\n")
        for name in builder.GUEST:
            put(self.src / "guest" / name, b"raise RuntimeError()\n")
        put(self.src / "guest/unrelated.py", b"never pack")
        self.module = b"\x7fELF\x02\x01\x01" + bytes(9) + b"\x01\x00\xb7\x00\0vermagic=" + RELEASE.encode() + b" SMP\0"
        self.paths = {}
        compressed = lzma.compress(self.module)
        for name in (*builder.MODULES, "cfg80211"):
            filename = name.replace("ghash_generic", "ghash-generic") + ".ko"
            if name == "loop":
                filename += ".xz"
            path = self.host / "lib/modules" / RELEASE / "kernel" / filename
            self.paths[name] = put(path, compressed if name == "loop" else self.module)
        self.reports = {name: f"insmod {path} \n".encode("ascii") for name, path in self.paths.items()}
        self.reports["mac80211_hwsim"] = (self.reports["loop"] + self.reports["cfg80211"]
                                          + self.reports["mac80211_hwsim"])
        self.reports["cmac"] = b"builtin cmac\n"

    def modprobe(self, command, **options):
        self.assertEqual(command[:-1], ["/usr/sbin/modprobe", "--show-depends", "--ignore-install",
                                         "--set-version", RELEASE])
        self.assertEqual(options["stdin"], subprocess.DEVNULL)
        self.assertEqual(options["stderr"], subprocess.DEVNULL)
        self.assertEqual(options["stdout"], subprocess.PIPE)
        self.assertTrue(options["check"] and 0 < options["timeout"] <= 15)
        self.assertFalse(options.get("shell", False))
        self.assertEqual(set(options["env"]), {"PATH", "LC_ALL"})
        return SimpleNamespace(stdout=self.reports[command[-1]])

    def build(self):
        builder.build(self.root, self.out, self.tools, self.digest)

    def refuse(self):
        with self.assertRaises((OSError, ValueError, lzma.LZMAError, subprocess.SubprocessError)):
            self.build()
        self.assertFalse(os.path.lexists(self.out))

    def test_bundle_contract_layout_hashes_modes_and_order(self):
        self.build()
        self.assertEqual([c.args[0][-1] for c in self.run.call_args_list],
                         ["loop", "overlay", "squashfs", "mac80211_hwsim", "virtio_rng",
                          "ccm", "cmac", "gcm", "ghash_generic"])
        self.assertEqual(stat.S_IMODE(self.out.stat().st_mode), 0o700)
        self.assertEqual({p.name for p in self.out.iterdir()}, {"Image", "lab.cpio", "SHA256SUMS"})
        for path in self.out.iterdir():
            self.assertEqual((path.lstat().st_mode, path.stat().st_nlink), (0o100600, 1))
        self.assertEqual((self.out / "Image").read_bytes(), self.image)
        cp = (self.out / "lab.cpio").read_bytes()
        self.assertEqual((self.out / "SHA256SUMS").read_text("ascii"),
                         f"{sha256(self.image).hexdigest()}  Image\n{sha256(cp).hexdigest()}  lab.cpio\n")
        files = archive(cp, self)
        expected = {name: (0o40755, b"") for name in (
            "bin", "dev", "proc", "sys", "run", "newroot", "modules", "etc", "opt",
            "opt/wlab", "opt/wlab/bin", "opt/wlab/lib", "units")}
        expected.update({
            "root.sqfs": (0o100600, self.root.read_bytes()),
            "init": (0o100755, (self.src / "init").read_bytes()),
            "bin/busybox": (0o100755, self.busy.read_bytes()),
            "opt/wlab/bin/busybox": (0o100755, self.busy.read_bytes()),
            "opt/wlab/lib/ld-linux-aarch64.so.1": (0o100755, elf()),
            "opt/wlab/lib/libc.so.6": (0o100644, elf("ld-linux-aarch64.so.1")),
            "opt/wlab/lib/libnl.so.1": (0o100644, self.actual.read_bytes()),
            "etc/wlab-kernel.release": (0o100644, (RELEASE + "\n").encode()),
            "etc/wlab-root.sha256": (0o100644, (self.digest + "  /run/demo/root.sqfs\n").encode()),
        })
        for name in ("iw", "hostapd", "dnsmasq"):
            expected["opt/wlab/bin/" + name] = (0o100755, (self.tools / "usr/sbin" / name).read_bytes())
        for name in ("config.py", "seat.py", "lab.py", "conversation.py", "peer.py"):
            expected["opt/wlab/" + name] = (0o100644, b"raise RuntimeError()\n")
        for name in ("wlab.target", "wlab.service", "wlab-seat.service", "wlab-supplicant.service", "wlab-nm.service"):
            expected["units/" + name] = (0o100644, b"[Unit]\n")
        for index, name in enumerate(("loop", "overlay", "squashfs", "cfg80211", "mac80211_hwsim",
                                      "virtio_rng", "ccm", "gcm", "ghash-generic"), 1):
            expected[f"modules/{index:02d}-{name}.ko"] = (0o100644, self.module)
        self.assertEqual(files, expected)
        self.out = self.out.with_name("again")
        self.build()
        self.assertEqual((self.out / "lab.cpio").read_bytes(), cp)

    def test_installed_tools_without_extracted_tree(self):
        (self.tools / "usr/sbin").rename(self.host / "usr/sbin")
        put(self.lib / "libnl.so.1", self.actual.read_bytes())
        self.tools = self.host
        self.build()
        self.assertTrue((self.out / "lab.cpio").is_file())

    def test_no_overwrite_or_repository_output(self):
        self.out.mkdir()
        marker = put(self.out / "preserved", b"untouched")
        with self.assertRaises(ValueError):
            self.build()
        self.assertEqual(marker.read_bytes(), b"untouched")
        self.out = self.src / "bundle"
        self.src.chmod(0o700)
        self.refuse()
        self.out = self.tools / "bundle"
        self.tools.chmod(0o700)
        self.refuse()
        self.run.assert_not_called()

    def test_require_private_canonical_destination(self):
        parent = self.out.parent / "visible"
        parent.mkdir()
        parent.chmod(0o755)
        self.out = parent / "bundle"
        self.refuse()
        parent.chmod(0o700)
        link = parent.parent / "alias"
        link.symlink_to(parent, target_is_directory=True)
        self.out = link / "bundle"
        self.refuse()
        self.out = parent / "bundle"
        self.out.symlink_to(parent / "absent")
        with self.assertRaises(ValueError):
            self.build()
        self.assertTrue(self.out.is_symlink())
        self.assertFalse((parent / "absent").exists())
        self.run.assert_not_called()

    def test_reject_linked_root_and_untrusted_tools_directory(self):
        original = self.root
        self.root = original.with_name("linked.sqfs")
        self.root.symlink_to(original)
        self.refuse()
        self.root = original
        self.tools.chmod(0o777)
        self.refuse()
        self.run.assert_not_called()

    def test_mismatched_root_or_kernel_refused_before_module_discovery(self):
        good = self.digest
        for bad in ("", good.upper(), "0" * 64):
            self.digest = bad
            self.refuse()
        self.digest = good
        put(self.kernel, self.image.replace(RELEASE.encode(), b"unrelated"))
        self.refuse()
        put(self.kernel, self.image)
        put(self.root, b"hsqs" + bytes(6000))
        self.digest = sha256(self.root.read_bytes()).hexdigest()
        self.refuse()
        self.run.assert_not_called()

    def test_invalid_binaries_and_escaping_soname(self):
        path = self.tools / "usr/sbin/hostapd"
        for data in (b"not an ELF", elf("libc.so.6"), elf("../libc.so.6", program=True),
                     elf("libmissing.so.1", program=True), elf("libc.so.6", program=True)[:500]):
            put(path, data, 0o755)
            self.refuse()
        put(path, elf("libnl.so.1", program=True), 0o755)
        self.link.unlink()
        self.link.symlink_to(self.lib / "libc.so.6")
        self.refuse()
        self.run.assert_not_called()

    def test_dynamic_busybox_and_bad_source_links(self):
        put(self.busy, elf("libc.so.6", program=True), 0o755)
        self.refuse()
        put(self.busy, elf(static=True), 0o755)
        init = self.src / "init"
        init.unlink()
        init.symlink_to(self.src / "guest/unrelated.py")
        self.refuse()
        self.run.assert_not_called()

    def test_reject_bad_module_plans_and_clean_partial_bundle(self):
        for bad in (b"", b"install /bin/false\n", b"insmod /outside/loop.ko\n",
                    self.reports["overlay"], self.reports["loop"].rstrip() + b" parameter=1\n"):
            self.reports["loop"] = bad
            self.refuse()
        self.reports["loop"] = f"insmod {self.paths['loop']}\n".encode()
        self.reports["mac80211_hwsim"] = b"builtin mac80211_hwsim\n"
        self.refuse()
        self.run.side_effect = subprocess.TimeoutExpired(["fixture"], 15)
        self.refuse()

    def test_bad_module_archive_and_release(self):
        for blob in (b"not xz", lzma.compress(self.module) + b"trailing",
                     lzma.compress(self.module.replace(RELEASE.encode(), b"another"))):
            put(self.paths["loop"], blob)
            self.refuse()

    def test_cli_errors_are_fixed_and_private(self):
        for args in (["--private-sentinel"], [str(self.root), str(self.out), "--tools", str(self.tools),
                     "--root-sha256", self.digest]):
            self.run.side_effect = RuntimeError("private-sentinel")
            output, errors = StringIO(), StringIO()
            with redirect_stdout(output), redirect_stderr(errors):
                self.assertEqual(builder.main(args), 1)
            self.assertEqual(output.getvalue(), "")
            self.assertEqual(errors.getvalue(), "Offline wireless simulation build refused.\n")
            self.assertFalse(self.out.exists())


class EnvironmentTests(unittest.TestCase):
    def test_unprivileged_debian_arm64_only(self):
        kernel = SimpleNamespace(sysname="Linux", machine="aarch64", release=RELEASE)
        distro = {"ID": "debian", "VERSION_ID": "13"}
        fake = SimpleNamespace(getuid=lambda: 1000, geteuid=lambda: 1000, uname=lambda: kernel)
        with patch.object(builder, "os", fake), patch.object(
                builder.platform, "freedesktop_os_release", return_value=distro):
            self.assertEqual(builder.builder_release(), RELEASE)
            for obj, key, value in ((fake, "geteuid", lambda: 0), (kernel, "machine", "x86_64"),
                                    (kernel, "release", "../other"), (kernel, "sysname", "Darwin")):
                with patch.object(obj, key, value), self.assertRaises(ValueError):
                    builder.builder_release()
            distro["VERSION_ID"] = "12"
            with self.assertRaises(ValueError):
                builder.builder_release()


if __name__ == "__main__":
    unittest.main()
