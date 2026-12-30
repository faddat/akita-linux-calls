# SPDX-License-Identifier: GPL-2.0-only
"""Build tiny synthetic archives. No kernel, executable, service or VM is run."""

from contextlib import redirect_stderr, redirect_stdout
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
from io import StringIO
import lzma
import os
from pathlib import Path
import stat
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


def load(name, path):
    spec = spec_from_file_location(name, path)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


builder = load("peer_vm_build", Path(__file__).resolve().with_name("build.py"))
base = builder.base
# Same inert ELF generator and independent newc decoder as the wireless tests.
fixtures = load("wlan_fixtures", builder.REPO / "native/tests/test_wlan_sim_build.py")
put, elf, archive = fixtures.put, fixtures.elf, fixtures.archive
RELEASE = "6.12.1+deb13-arm64"
HELPER = elf(static=True) + b"MM_PEER_LAB test-root.der https://127.0.0.1:33443/ voice_frame --voice-version"
RELAY = elf(static=True) + b"iroh-relay config-path 1.7.0"


class BuilderTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.system = self.root / "debian"
        self.out = self.root / "runtime"
        self.args = SimpleNamespace(
            output=self.out,
            helper=put(self.root / "mm-chat-peer-lab", HELPER, 0o700),
            helper_sha256=sha256(HELPER).hexdigest(),
            relay=put(self.root / "iroh-relay", RELAY, 0o700),
            relay_sha256=sha256(RELAY).hexdigest(),
        )
        self.enterContext(patch.object(base, "SYSTEM", self.system))
        self.enterContext(patch.object(base, "builder_release", return_value=RELEASE))
        self.commands = Mock(side_effect=self.command)
        self.enterContext(patch.object(subprocess, "run", self.commands))
        self.enterContext(patch.object(subprocess, "Popen", side_effect=AssertionError("Unexpected execution")))
        self.image = bytes(56) + b"ARM\x64" + bytes(4) + b"Linux version " + RELEASE.encode() + b" test"
        self.kernel = put(self.system / "boot" / ("vmlinuz-" + RELEASE), self.image)
        self.busy = put(self.system / "usr/bin/busybox", elf(static=True), 0o755)
        self.programs = {
            "usr/bin/python3.13": elf("libpython3.13.so.1.0", program=True),
            "usr/bin/openssl": elf("libcrypto.so.3", program=True),
            "usr/bin/unshare": elf("libc.so.6", program=True),
            "usr/bin/setpriv": elf("libcap.so.2", program=True),
            "usr/sbin/ip": elf("libbpf.so.1", program=True),
        }
        for name, data in self.programs.items():
            put(self.system / name, data, 0o755)
        self.lib = self.system / "usr/lib/aarch64-linux-gnu"
        put(self.lib / base.LOADER, elf(), 0o755)
        put(self.lib / "libc.so.6", elf(base.LOADER))
        for name in ("libpython3.13.so.1.0", "libcrypto.so.3", "libcap.so.2", "libbpf.so.1"):
            put(self.lib / name, elf("libc.so.6"))
        put(self.lib / "libssl.so.3.1", elf("libcrypto.so.3"))
        self.ssl = self.lib / "libssl.so.3"
        self.ssl.symlink_to("libssl.so.3.1")
        self.python = self.system / "usr/lib/python3.13"
        self.sources = {
            "encodings/__init__.py": b"# encodings",
            "http/__init__.py": b"",
            "http/client.py": b"# client",
            "http/server.py": b"# server",
            "ssl.py": b"# ssl",
            "socket.py": b"# socket",
            "subprocess.py": b"# subprocess",
            "concurrent/futures/thread.py": b"# thread",
            "lib-dynload/_ssl.cpython-313-aarch64-linux-gnu.so": elf("libssl.so.3"),
            "lib-dynload/_socket.so": elf("libc.so.6"),
            "lib-dynload/_posixsubprocess.so": elf("libc.so.6"),
        }
        for name, data in self.sources.items():
            put(self.python / name, data)
        excluded = ("sitecustomize.py", "usercustomize.py", "startup.pth", "test/example.py",
                    "site-packages/extra.py", "lib-dynload/_sqlite3.so", "alias.py")
        (self.python / "alias.py").symlink_to("ssl.py")
        self.listing = b"/usr/lib/python3/dist-packages/package.py\n" + b"".join(
            f"/usr/lib/python3.13/{name}\n".encode() for name in (*self.sources, *excluded, "http/client.py")
        )
        (self.system / "lib").symlink_to("usr/lib")
        self.module = b"\x7fELF\x02\x01\x01" + bytes(9) + b"\x01\0\xb7\0vermagic=" + RELEASE.encode() + b" SMP\0"
        self.rng = put(self.system / "lib/modules" / RELEASE / "virtio-rng.ko.xz", lzma.compress(self.module))
        self.plan = f"insmod {self.rng}\n".encode()

    def command(self, args, **options):
        self.assertEqual(options["stdin"], subprocess.DEVNULL)
        self.assertEqual(options["stdout"], subprocess.PIPE)
        self.assertEqual(options["stderr"], subprocess.DEVNULL)
        self.assertEqual(options["cwd"], "/")
        self.assertTrue(options["check"] and 0 < options["timeout"] <= 20)
        self.assertFalse(options.get("shell", False))
        self.assertEqual(set(options["env"]), {"LC_ALL", "PATH"})
        self.assertEqual(options["env"]["LC_ALL"], "C")
        if args[0] == "/usr/bin/dpkg-query":
            self.assertEqual(args[1:], ["-L", "libpython3.13-minimal", "libpython3.13-stdlib"])
            return SimpleNamespace(stdout=self.listing)
        self.assertEqual(args, ["/usr/sbin/modprobe", "--show-depends", "--ignore-install",
                                "--set-version", RELEASE, "virtio_rng"])
        return SimpleNamespace(stdout=self.plan)

    def refuse(self, **changes):
        args = SimpleNamespace(**(vars(self.args) | changes))
        with self.assertRaises((OSError, ValueError, subprocess.SubprocessError, lzma.LZMAError)):
            builder.build(args)
        self.assertFalse(os.path.lexists(args.output))

    def test_runtime_is_reproducible_owner_only_and_supports_runner_paths(self):
        builder.build(self.args)
        self.assertEqual(self.commands.call_count, 2)
        self.assertEqual(stat.S_IMODE(self.out.stat().st_mode), 0o700)
        self.assertEqual({p.name for p in self.out.iterdir()}, {"Image", "runtime.cpio", "SHA256SUMS"})
        for path in self.out.iterdir():
            self.assertEqual((path.lstat().st_mode, path.lstat().st_nlink), (0o100600, 1))
        self.assertEqual((self.out / "Image").read_bytes(), self.image)
        data = (self.out / "runtime.cpio").read_bytes()
        self.assertEqual((self.out / "SHA256SUMS").read_text("ascii"),
                         f"{sha256(self.image).hexdigest()}  Image\n{sha256(data).hexdigest()}  runtime.cpio\n")
        files = archive(data, self)
        for directory in ("proc", "dev", "sys", "run", "tmp", "modules", "opt", "home/lab"):
            self.assertEqual(files[directory], (0o40755, b""))
        self.assertEqual(files["etc/peer-release"], (0o100644, (RELEASE + "\n").encode()))
        self.assertEqual(files["modules/01-virtio-rng.ko"], (0o100644, self.module))
        self.assertEqual(files["bin/busybox"], (0o100755, elf(static=True)))
        self.assertEqual(files["bin/mm-chat-peer-lab"], (0o100755, HELPER))
        self.assertEqual(files["bin/iroh-relay"], (0o100755, RELAY))
        for name, data in self.programs.items():
            self.assertEqual(files[name], (0o100755, data))
        self.assertEqual(files["lib/" + base.LOADER], (0o100755, elf()))
        self.assertEqual(files["lib/libssl.so.3"], (0o100644, elf("libcrypto.so.3")))
        self.assertEqual(files["lib/libpython3.13.so.1.0"], (0o100644, elf("libc.so.6")))
        python = {name: record for name, record in files.items()
                  if name.startswith("usr/lib/python") and stat.S_ISREG(record[0])}
        self.assertEqual(python, {"usr/lib/python3.13/" + name: (0o100644, data or b"\n")
                                  for name, data in self.sources.items()})
        self.assertIn(b"lab:!:1000:1000:", files["etc/passwd"][1])
        self.assertIn(b"udp 17", files["etc/protocols"][1])
        self.assertIn(b"[req]", files["usr/lib/ssl/openssl.cnf"][1])
        self.assertNotIn("init", files)
        self.assertFalse(any(name.endswith((".pem", ".key", ".der")) or "firmware" in name for name in files))
        second = self.root / "second"
        self.listing = b"\n".join(reversed(self.listing.splitlines()))
        builder.build(SimpleNamespace(**(vars(self.args) | {"output": second})))
        for path in self.out.iterdir():
            self.assertEqual(path.read_bytes(), (second / path.name).read_bytes())

    def test_both_executables_need_absolute_canonical_paths_permissions_and_pins(self):
        for key in ("helper", "relay"):
            path = getattr(self.args, key)
            for digest in ("", "A" * 64, "a" * 63, "0" * 64):
                self.refuse(**{key + "_sha256": digest})
            self.refuse(**{key: Path(path.name)})
            linked = path.with_name("alias-" + key)
            linked.symlink_to(path)
            self.refuse(**{key: linked})
            for mode in (0o600, 0o777):
                path.chmod(mode)
                self.refuse()
            path.chmod(0o700)
        self.commands.assert_not_called()

    def test_even_matching_hash_cannot_select_swapped_unpatched_or_dynamic_binary(self):
        for key, data in (
            ("helper", RELAY), ("relay", HELPER), ("helper", HELPER.replace(b"MM_PEER_LAB", b"")),
            ("helper", HELPER.replace(b"--voice-version", b"")), ("relay", RELAY.replace(b"1.7.0", b"1.6.0")),
            ("relay", RELAY[:18] + b"\x3e\x00" + RELAY[20:]),
            ("helper", elf("libc.so.6", program=True) + HELPER),
        ):
            with self.subTest(key=key):
                self.refuse(**{key: put(self.root / "wrong", data, 0o700), key + "_sha256": sha256(data).hexdigest()})
        self.commands.assert_not_called()

    def test_refuse_overwrite_and_unsafe_output_before_queries(self):
        self.out.mkdir()
        marker = put(self.out / "keep", b"untouched")
        with self.assertRaises(ValueError):
            builder.build(self.args)
        self.assertEqual(marker.read_bytes(), b"untouched")
        self.out.chmod(0o755)
        self.refuse(output=self.out / "unsafe")
        alias = self.root / "alias"
        alias.symlink_to(self.root)
        self.refuse(output=alias / "linked")
        self.commands.assert_not_called()

    def test_kernel_and_module_must_match_release_but_rng_can_be_builtin(self):
        for image in (self.image.replace(b"ARM\x64", b"nope"), self.image.replace(RELEASE.encode(), b"other")):
            self.kernel.write_bytes(image)
            self.refuse()
        self.commands.assert_not_called()
        self.kernel.write_bytes(self.image)
        self.rng.write_bytes(lzma.compress(self.module.replace(RELEASE.encode(), b"other")))
        self.refuse()
        self.plan = b"builtin unrelated\n"
        self.refuse()
        self.plan = b"builtin virtio_rng\n"
        builder.build(self.args)
        files = archive((self.out / "runtime.cpio").read_bytes(), self)
        self.assertFalse(any(name.endswith(".ko") for name in files))

    def test_incomplete_unsafe_or_unavailable_packages(self):
        valid = self.listing
        for listing in (b"", valid.replace(b"http/server.py", b"sitecustomize.py"),
                        valid + b"/usr/lib/python3.13/../../unrelated.py\n"):
            self.listing = listing
            self.refuse()
        self.listing = valid
        self.ssl.unlink()
        self.refuse()
        self.ssl.symlink_to(put(self.root / "outside", elf()))
        self.refuse()
        self.commands.side_effect = subprocess.TimeoutExpired(["fixture"], 20)
        self.refuse()

    def test_abort_during_archive_removes_only_new_files(self):
        before = set(self.root.iterdir())
        with patch.object(base, "newc", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            builder.build(self.args)
        self.assertEqual(set(self.root.iterdir()), before)

    def test_cli_requires_both_pins_and_keeps_diagnostics_private(self):
        args = [str(self.out), "--helper", str(self.args.helper), "--helper-sha256", self.args.helper_sha256,
                "--relay", str(self.args.relay), "--relay-sha256", self.args.relay_sha256]
        for invalid in (args[:-2], args[:3] + args[5:], args + ["--unexpected"]):
            output, errors = StringIO(), StringIO()
            with redirect_stderr(errors), redirect_stdout(output):
                self.assertEqual(builder.main(invalid), 1)
            self.assertEqual(output.getvalue(), "")
            self.assertNotIn(str(self.root), errors.getvalue())
            self.assertNotIn("Traceback", errors.getvalue())
        self.commands.assert_not_called()
        self.rng.write_bytes(b"broken XZ")
        with redirect_stderr(StringIO()):
            self.assertEqual(builder.main(args), 1)
        self.assertFalse(self.out.exists())


if __name__ == "__main__":
    unittest.main()
