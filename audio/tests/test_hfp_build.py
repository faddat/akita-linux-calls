# SPDX-License-Identifier: GPL-2.0-only
"""Offline checks for the headset runtime and shared CPIO/module planner."""

from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
from io import BytesIO
import lzma
import os
from pathlib import Path
import stat
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


ROOT = Path(__file__).resolve().parents[2]
RELEASE = "6.12.1+deb13-arm64"
PYTHON = "usr/lib/python3.13"
PACKAGES = "usr/lib/python3/dist-packages"


def load(name, path):
    spec = spec_from_file_location(name, ROOT / path)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


builder = load("hfp_build", "audio/headset-lab/build.py")
base = builder.base
# Reuse the wireless simulation's inert ELF generator and independent CPIO reader.
fixtures = load("wlan_fixtures", "native/tests/test_wlan_sim_build.py")
put, elf, archive = fixtures.put, fixtures.elf, fixtures.archive


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.system = self.root / "system"
        self.tools = self.root / "tools"
        # Do not inherit a group-writable directory from the test runner.
        self.tools.mkdir(mode=0o700)
        self.out = self.root / "bundle"
        self.enterContext(patch.object(base, "builder_release", return_value=RELEASE))
        self.run = Mock(side_effect=self.command)
        fake = SimpleNamespace(run=self.run, PIPE=subprocess.PIPE, DEVNULL=subprocess.DEVNULL)
        for module in (builder, base):
            self.enterContext(patch.object(module, "SYSTEM", self.system))
            self.enterContext(patch.object(module, "subprocess", fake))
        self.enterContext(patch.object(builder, "Path", self.private_path))
        self.image = bytes(56) + b"ARM\x64" + bytes(4) + b"Linux version " + RELEASE.encode() + b" test"
        self.kernel = put(self.system / "boot" / ("vmlinuz-" + RELEASE), self.image)
        self.helper = elf(static=True) + b"synthetic voice lab"
        self.btvirt = elf("libvirt-test.so", program=True)
        self.args = SimpleNamespace(
            output=self.out, tools=self.tools,
            helper=put(self.root / "helper", self.helper, 0o700),
            helper_sha256=sha256(self.helper).hexdigest(),
            btvirt=put(self.root / "btvirt", self.btvirt, 0o700),
            btvirt_sha256=sha256(self.btvirt).hexdigest(),
        )
        self.busy = put(self.system / "usr/bin/busybox", elf(static=True), 0o755)
        for directory, programs in (
            (self.system, ("usr/bin/python3.13", "usr/bin/dbus-daemon")),
            (self.tools, ("usr/libexec/bluetooth/bluetoothd", "usr/bin/btattach", "usr/bin/bluealsa")),
        ):
            for program in programs:
                put(directory / program, elf("libc.so.6", program=True), 0o755)
        self.lib = self.system / builder.LIB
        put(self.lib / base.LOADER, elf(), 0o755)
        put(self.lib / "libc.so.6", elf(base.LOADER))
        for name in ("libgio-2.0.so.0", "libgobject-2.0.so.0", "libglib-2.0.so.0", "libextension.so"):
            put(self.lib / name, elf("libc.so.6"))
        put(self.tools / builder.LIB / "libvirt-test.so", elf("libc.so.6"))
        for name in ("GIRepository", "GModule", "GObject", "GLib", "Gio"):
            put(self.lib / "girepository-1.0" / (name + "-2.0.typelib"), name.encode())
        self.sources = {
            f"{PYTHON}/pathlib.py": b"# stub",
            f"{PYTHON}/lib-dynload/termios.cpython-313-aarch64-linux-gnu.so": elf("libc.so.6"),
            f"{PACKAGES}/dbus/__init__.py": b"",
            f"{PACKAGES}/_dbus_bindings.so": elf("libextension.so"),
        }
        for name, data in self.sources.items():
            put(self.system / name, data)
        forbidden = (
            "usr/share/doc/example.py", f"{PYTHON}/test/demo.py", f"{PYTHON}/sitecustomize.py",
            f"{PYTHON}/lib-dynload/extra.so", f"{PACKAGES}/usercustomize.py",
            f"{PACKAGES}/bootstrap.pth", f"{PYTHON}/link.py",
        )
        (self.system / PYTHON / "link.py").symlink_to("pathlib.py")
        self.packages = "".join("/" + name + "\n" for name in (*self.sources, *forbidden, *self.sources)).encode()

        # Model usrmerge, repeated shared dependencies, builtin crypto and XZ.
        (self.system / "lib").symlink_to("usr/lib")
        self.module_dir = self.system / "lib/modules" / RELEASE / "kernel"
        self.module = b"\x7fELF\x02\x01\x01" + bytes(9) + b"\x01\0\xb7\0vermagic=" + RELEASE.encode() + b" SMP\0"
        self.bt = put(self.module_dir / "bluetooth.ko.xz", lzma.compress(self.module))
        self.uart = put(self.module_dir / "hci-uart.ko", self.module + b"uart")
        self.rfcomm = put(self.module_dir / "rfcomm.ko", self.module + b"rfcomm")
        self.reports = {name: f"builtin {name}\n".encode() for name in builder.MODULES}
        self.reports.update(hci_uart=self.plan(self.bt, self.uart), rfcomm=self.plan(self.bt, self.rfcomm))

    def private_path(self, value):
        # Redirect both absolute /usr/bin inputs and the mocked dpkg listing.
        path = Path(value)
        if path.is_absolute() and not path.is_relative_to(self.root):
            return self.system / path.relative_to("/")
        return path

    @staticmethod
    def plan(*paths):
        return "".join(f"insmod {path}\n" for path in paths).encode()

    def command(self, args, **options):
        self.assertFalse(options.get("shell", False))
        self.assertTrue(options["check"] and 0 < options["timeout"] <= 20)
        self.assertEqual(options["stdin"], subprocess.DEVNULL)
        self.assertEqual(options["stdout"], subprocess.PIPE)
        self.assertEqual(set(options["env"]), {"PATH", "LC_ALL"})
        self.assertEqual(options["env"]["LC_ALL"], "C")
        if args[0] == "/usr/bin/dpkg-query":
            self.assertEqual(args[1:], ["-L", "libpython3.13-minimal", "libpython3.13-stdlib",
                                        "python3-dbus", "python3-gi"])
            return SimpleNamespace(stdout=self.packages)
        self.assertEqual(args[:-1], ["/usr/sbin/modprobe", "--show-depends", "--ignore-install",
                                     "--set-version", RELEASE])
        return SimpleNamespace(stdout=self.reports[args[-1]])

    def refuse(self, **changes):
        args = SimpleNamespace(**(vars(self.args) | changes))
        with self.assertRaises((ValueError, OSError, lzma.LZMAError, subprocess.SubprocessError)):
            builder.build(args)
        self.assertFalse(os.path.lexists(args.output))

    def test_private_reproducible_archive_and_transitive_libraries(self):
        builder.build(self.args)
        self.assertEqual(stat.S_IMODE(self.out.stat().st_mode), 0o700)
        self.assertEqual({p.name for p in self.out.iterdir()}, {"Image", "runtime.cpio", "SHA256SUMS"})
        for path in self.out.iterdir():
            meta = path.lstat()
            self.assertEqual((meta.st_mode, meta.st_nlink), (0o100600, 1))
        self.assertEqual((self.out / "Image").read_bytes(), self.image)
        data = (self.out / "runtime.cpio").read_bytes()
        self.assertEqual((self.out / "SHA256SUMS").read_text("ascii"),
                         f"{sha256(self.image).hexdigest()}  Image\n{sha256(data).hexdigest()}  runtime.cpio\n")
        records = archive(data, self)
        self.assertNotIn("init", records)  # The runner appends the scripts separately.
        self.assertEqual(records["etc/hfp-release"], (0o100644, (RELEASE + "\n").encode()))
        self.assertEqual(records["bin/btvirt"], (0o100755, self.btvirt))
        self.assertEqual(records["bin/mm-chat"], (0o100755, self.helper))
        self.assertEqual(records["bin/busybox"], (0o100755, elf(static=True)))
        for name in ("bin/bluealsa", "bin/btattach", "bin/bluetoothd", "bin/dbus-daemon", "usr/bin/python3.13"):
            self.assertEqual(records[name], (0o100755, elf("libc.so.6", program=True)))
        self.assertEqual(records["lib/" + base.LOADER], (0o100755, elf()))
        for name in ("libvirt-test.so", "libextension.so"):
            self.assertEqual(records["lib/" + name], (0o100644, elf("libc.so.6")))
        self.assertEqual(records["lib/libc.so.6"], (0o100644, elf(base.LOADER)))
        self.assertEqual(records[builder.LIB + "/girepository-1.0/Gio-2.0.typelib"], (0o100644, b"Gio"))
        python = {name: record for name, record in records.items()
                  if name.startswith("usr/lib/python") and stat.S_ISREG(record[0])}
        self.assertEqual(python, {name: (0o100644, data or b"\n") for name, data in self.sources.items()})
        self.assertEqual([name for name in records if name.startswith("modules/")],
                         ["modules/01-bluetooth.ko", "modules/02-hci-uart.ko", "modules/03-rfcomm.ko"])
        self.assertEqual(records["modules/01-bluetooth.ko"], (0o100644, self.module))
        self.assertEqual(records["modules/02-hci-uart.ko"], (0o100644, self.module + b"uart"))
        self.assertEqual(records["modules/03-rfcomm.ko"], (0o100644, self.module + b"rfcomm"))
        second = self.root / "second"
        builder.build(SimpleNamespace(**(vars(self.args) | {"output": second})))
        for path in self.out.iterdir():
            self.assertEqual(path.read_bytes(), (second / path.name).read_bytes())

    def test_digest_permissions_and_kernel_checked_before_discovery(self):
        for key in ("helper_sha256", "btvirt_sha256"):
            for digest in ("", "a" * 63, "B" * 64, "0" * 64):
                self.refuse(**{key: digest})
        for key in ("helper", "btvirt"):
            path = getattr(self.args, key)
            link = self.root / ("link-" + key)
            link.symlink_to(path)
            self.refuse(**{key: link})
            for mode in (0o600, 0o777):
                path.chmod(mode)
                self.refuse()
            path.chmod(0o700)
        for data in (self.image.replace(b"ARM\x64", b"abcd"), self.image.replace(RELEASE.encode(), b"wrong")):
            self.kernel.write_bytes(data)
            self.refuse()
        self.run.assert_not_called()

    def test_rehashed_invalid_elf_and_inverted_static_policy(self):
        for key, data in (("helper", self.btvirt), ("btvirt", self.helper),
                          ("helper", self.helper[:18] + b"\x3e\x00" + self.helper[20:]),
                          ("btvirt", elf("../bad.so", program=True))):
            bad = put(self.root / "wrong", data, 0o700)
            self.refuse(**{key: bad, key + "_sha256": sha256(data).hexdigest()})
        self.busy.write_bytes(self.btvirt)
        self.refuse()
        self.run.assert_not_called()

    def test_reject_existing_and_unsafe_destinations(self):
        self.out.mkdir()
        marker = put(self.out / "marker", b"unchanged")
        with self.assertRaises(ValueError):
            builder.build(self.args)
        self.assertEqual(marker.read_bytes(), b"unchanged")
        alias = self.root / "linked"
        alias.symlink_to(self.root)
        self.refuse(output=alias / "via-symlink")
        self.out.chmod(0o755)
        self.refuse(output=self.out / "visible")
        self.tools.chmod(0o700)
        self.refuse(output=self.tools / "inside-tools")
        self.refuse(output=self.root / "inside-system", tools=self.system)
        self.tools.chmod(0o777)
        self.refuse(output=self.root / "unsafe-tools")
        self.run.assert_not_called()

    def test_partial_publication_is_rolled_back(self):
        before = set(self.root.iterdir())
        link = os.link

        def interrupted(source, dest):
            if any(self.out.iterdir()):
                raise KeyboardInterrupt
            link(source, dest)

        with patch.object(builder.os, "link", side_effect=interrupted), self.assertRaises(KeyboardInterrupt):
            builder.build(self.args)
        self.assertEqual(set(self.root.iterdir()), before)

    def test_missing_extension_dependency_and_escaping_soname(self):
        (self.lib / "libextension.so").unlink()
        self.refuse()
        (self.lib / "libextension.so").symlink_to(put(self.root / "outside", elf()))
        self.refuse()

    def test_required_modules_must_be_loadable_files(self):
        with patch.dict(self.reports, hci_uart=b"builtin hci_uart\n"):
            self.refuse()
        with patch.dict(self.reports, rfcomm=b"builtin rfcomm\n"):
            self.refuse()
        with patch.dict(self.reports, hci_uart=self.plan(self.uart), rfcomm=self.plan(self.rfcomm)):
            self.refuse()
        wrong_release = self.module.replace(RELEASE.encode(), b"other")
        for corrupt in (b"broken xz", lzma.compress(self.module) + b"extra", lzma.compress(wrong_release)):
            self.bt.write_bytes(corrupt)
            self.refuse()

    def test_module_plan_rejects_ambiguous_sources_and_commands(self):
        other = put(self.module_dir / "other/hci_uart.ko", self.module)
        link = self.module_dir / "other/rfcomm.ko"
        link.symlink_to(put(self.root / "rfcomm.ko", self.module))
        for plan in (self.plan(other, self.rfcomm), self.plan(link), self.plan(self.uart),
                     b"install /bin/false\n", b"builtin unrelated\n", self.plan(self.rfcomm).rstrip() + b" opt=1\n"):
            with patch.dict(self.reports, rfcomm=plan):
                self.refuse()
        self.run.side_effect = subprocess.TimeoutExpired(["fixture"], 15)
        self.refuse()

    def test_wireless_default_still_requires_hwsim(self):
        with patch.object(base, "module_plan", return_value=[]) as plan:
            self.assertEqual(list(base.modules(RELEASE)), [])
        plan.assert_called_once_with(RELEASE, base.MODULES, ("mac80211_hwsim",))


class ArchiveTests(unittest.TestCase):
    def test_appended_overlay_with_custom_directories(self):
        stream = BytesIO()
        base.newc(stream, [("bin/btvirt", 0o755, b"inert")], directories=("bin",))
        first = stream.getvalue()
        base.newc(stream, [("opt/a.py", 0o644, b"# stub"), ("etc/test.conf", 0o600, b"conf")],
                  directories=("etc", "opt"))
        self.assertTrue(stream.getvalue().startswith(first))
        self.assertEqual(archive(stream.getvalue()[len(first):], self), {
            "etc": (0o40755, b""), "opt": (0o40755, b""),
            "opt/a.py": (0o100644, b"# stub"), "etc/test.conf": (0o100600, b"conf"),
        })

    def test_reject_noncanonical_names_and_invalid_payloads(self):
        for name in ("/", ".", "..", "/bin/x", "bin/../bin/x", "bin//x", "bin/./x", "bin/x/", "no/x", "bad name"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                base.newc(BytesIO(), [(name, 0o644, b"x")], directories=("bin",))
        for dirs in (("/",), (".",), ("bin", "bin"), ("bin", "bin//sub")):
            with self.subTest(dirs=dirs), self.assertRaises(ValueError):
                base.newc(BytesIO(), [], directories=dirs)
        item = ("test", 0o644, b"x")
        for items in ((item, item), (("bin", 0o644, b"x"),), (("file", 0o777, b"x"),), (("file", 0o644, b""),)):
            with self.assertRaises(ValueError):
                base.newc(BytesIO(), items, directories=("bin",))

    def test_archive_limit_includes_existing_data_and_padded_trailer(self):
        # Scale the 128 MiB cap down to 896 bytes. Each segment fits alone.
        stream = BytesIO()
        with patch.object(base, "MIB", 7):
            base.newc(stream, [("stub", 0o644, b"fixture")], directories=())
            self.assertEqual(stream.tell(), 512)
            with self.assertRaises(ValueError):
                base.newc(stream, [("init", 0o755, b"fixture")], directories=())


if __name__ == "__main__":
    unittest.main()
