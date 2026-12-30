# SPDX-License-Identifier: GPL-2.0-only
"""Offline checks of the cross-build recipe. No compilers or devices required."""

import hashlib
import importlib.util
import os
import shlex
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

SOURCE = Path(__file__).resolve().parents[1] / "chat/build/build.py"
spec = importlib.util.spec_from_file_location("chat_build", SOURCE)
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)


class ChatBuildTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)

    def test_build_is_locked_and_bounded(self):
        with patch.dict(
            os.environ, {"CARGO_NET_OFFLINE": "false", "RUSTFLAGS": "custom"}
        ):
            env = builder.environment(self.work)
        self.assertEqual(env["CARGO_NET_OFFLINE"], "true")
        self.assertEqual(env["CARGO_HOME"], str(self.work / "cargo"))
        self.assertNotIn("RUSTFLAGS", env)
        for name, triple in builder.TARGETS.items():
            args = builder.cargo_args(name)
            for flag in ("--offline", "--locked", "--release"):
                self.assertIn(flag, args)
            self.assertEqual(args[args.index("--jobs") + 1], "3")
            self.assertEqual(args[args.index("--target") + 1], triple)
            self.assertEqual("--lib" in args, name != "linux")
            self.assertEqual("--bin" in args, name in ("linux", "mac"))

    def test_voice_is_opt_in_across_all_targets(self):
        for name in builder.TARGETS:
            default = builder.cargo_args(name)
            self.assertNotIn("--features", default)
            enabled = builder.cargo_args(name, voice=True)
            pos = enabled.index("--features")
            self.assertEqual(enabled[pos:pos + 2], ["--features", "voice"])
            self.assertEqual(default, enabled[:pos] + enabled[pos + 2:])

    def test_mac_patch_rejects_wrong_archive_before_unpack(self):
        project = builder.snapshot(self.work)
        cache = self.work / "cargo/registry/cache/index.crates.io-test"
        cache.mkdir(parents=True)
        (cache / "netwatch-0.20.3.crate").write_bytes(b"invalid")
        original = (project / "Cargo.lock").read_bytes()
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            builder.prepare_mac(self.work)
        self.assertEqual((project / "Cargo.lock").read_bytes(), original)
        self.assertFalse((self.work / "polling-netwatch").exists())

    def test_cache_uses_only_locked_archives(self):
        home = self.work / "cache-source"
        key = "index.crates.io-test"
        cache = home / "registry/cache" / key
        cache.mkdir(parents=True)
        (home / "registry/index" / key).mkdir(parents=True)
        (self.work / "core").mkdir()
        body = b"selected"
        (self.work / "core/Cargo.lock").write_text(
            '[[package]]\nname = "one"\nversion = "1"\n'
            f'checksum = "{hashlib.sha256(body).hexdigest()}"\n'
        )
        (cache / "one-1.crate").write_bytes(b"bad")
        (cache / "other-2.crate").write_bytes(b"other")
        with self.assertRaisesRegex(ValueError, "checksum"):
            builder.seed_cache(self.work, [home])
        (cache / "one-1.crate").write_bytes(body)
        builder.seed_cache(self.work, [home])
        destination = self.work / "cargo/registry/cache" / key
        self.assertEqual([p.name for p in destination.iterdir()], ["one-1.crate"])

    def test_android_rejects_wrong_ndk(self):
        (self.work / "source.properties").write_text("Pkg.Revision = 27.0\n")
        with self.assertRaisesRegex(ValueError, "NDK"):
            builder.android_tools(self.work)

    def test_linux_toolchain_checked_before_use(self):
        (self.work / (builder.STD + ".tar.xz")).write_bytes(b"unverified")
        with patch.object(builder.subprocess, "run") as unpack:
            with self.assertRaisesRegex(ValueError, "checksum"):
                builder.linux_tools(self.work, self.work)
            unpack.assert_not_called()

    def test_path_flags_preserve_linux_options_and_spaces(self):
        env = {
            "CARGO_ENCODED_RUSTFLAGS": "--sysroot=/compiler\x1f-Clink-self-contained=yes"
        }
        builder.remap(
            env, "aarch64-unknown-linux-musl", [("/private/build here", "/build")]
        )
        flags = env["CARGO_ENCODED_RUSTFLAGS"].split("\x1f")
        self.assertEqual(
            flags[:2], ["--sysroot=/compiler", "-Clink-self-contained=yes"]
        )
        self.assertIn("--remap-path-scope=all", flags)
        self.assertIn("--remap-path-prefix=/private/build here=/build", flags)
        self.assertEqual(env["CC_SHELL_ESCAPED_FLAGS"], "1")
        for key in ("CFLAGS", "CXXFLAGS"):
            self.assertEqual(
                shlex.split(env[key + "_aarch64_unknown_linux_musl"]),
                ["-ffile-prefix-map=/private/build here=/build"],
            )

    def test_private_path_rejected_without_disclosure(self):
        output = self.work / "archive.a"
        for private in (
            b"/Users/example/",
            b"/private/var/folders/test/",
            os.fsencode(self.work),
        ):
            output.write_bytes(b"before\x00" + private + b"src/main.rs")
            with self.assertRaises(ValueError) as error:
                builder.validate_paths(output, self.work)
            self.assertNotIn(os.fsdecode(private), str(error.exception))
        output.write_bytes(b"/build/src/main.rs")
        builder.validate_paths(output, self.work)

    def test_cleanup_rechecks_linked_input_before_publication(self):
        release = self.work / "release"
        release.mkdir()
        (release / "mm-chat").write_bytes(b"example/Users/example/temporary")
        with self.assertRaisesRegex(ValueError, "Build path"):
            builder.clean_release("linux", self.work, release, {})
        self.assertTrue((release / "mm-chat").is_file())
        self.assertFalse((self.work / "linux").exists())

    def test_output_never_overwrites(self):
        (self.work / "mac").mkdir()
        old = self.work / "mac/mm-chat"
        old.write_bytes(b"previous")
        with self.assertRaisesRegex(ValueError, "fresh"):
            builder.publish("mac", self.work, self.work)
        self.assertEqual(old.read_bytes(), b"previous")
        self.assertFalse((self.work / "mac/libmm_chat.a").exists())
        (self.work / "sim").symlink_to(self.work / "mac")
        with self.assertRaisesRegex(ValueError, "fresh"):
            builder.check_output(self.work, ["sim"])


if __name__ == "__main__":
    unittest.main()
