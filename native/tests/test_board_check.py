#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Synthetic tests for native.board_check; no project keys or assets used."""

from __future__ import annotations

import hashlib
import base64
import os
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

from native import board_check


def cpio_record(name: str, mode: int, data: bytes = b"") -> bytes:
    encoded = name.encode("utf-8") + b"\0"
    fields = [0, mode, 0, 0, 1, 0, len(data), 0, 0, 0, 0, len(encoded), 0]
    result = b"070701" + b"".join(f"{value:08x}".encode("ascii") for value in fields) + encoded
    result += b"\0" * (-len(result) % 4)
    result += data
    return result + b"\0" * (-len(result) % 4)


def write_archive(path: Path, entries: list[tuple[str, int, bytes]]) -> None:
    raw = b"".join(cpio_record(name, mode, data) for name, mode, data in entries)
    raw += cpio_record("TRAILER!!!", 0)
    source = path.with_suffix(".cpio")
    source.write_bytes(raw)
    subprocess.run(["lz4", "-q", "-f", str(source), str(path)], check=True)
    source.unlink()
    path.chmod(0o600)


def keypair(directory: Path, name: str) -> tuple[Path, Path]:
    private = directory / name
    subprocess.run(
        ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(private)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=True,
    )
    private.chmod(0o600)
    public = Path(str(private) + ".pub")
    public.chmod(0o600)
    return private, public


def refresh_sums(board: Path, dtb="zuma-akita.dtb") -> None:
    lines = []
    for name in sorted((board_check.PAYLOADS - {"zuma-akita.dtb"}) | {dtb}):
        digest = hashlib.sha256((board / name).read_bytes()).hexdigest()
        lines.append(f"{digest}  {name}\n")
    sums = board / "SHA256SUMS"
    sums.write_text("".join(lines), encoding="ascii")
    sums.chmod(0o600)


class BoardCheckTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not all(map(shutil.which, ("ssh-keygen", "lz4", "dtc", "fdtget"))):
            raise unittest.SkipTest("ssh-keygen, lz4 and device tree tools are required")

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="board-check-test-")
        self.root = Path(self.temporary.name)
        self.keys = self.root / "keys"
        self.keys.mkdir(mode=0o700)
        self.board = self.root / "board"
        self.board.mkdir(mode=0o700)
        self.client_key, self.client_pub = keypair(self.keys, "client")
        self.host_key, self.host_pub = keypair(self.keys, "host")
        convert = shutil.which("dropbearconvert")
        if convert:
            path = self.keys / "host.dropbear"
            subprocess.run([convert, "openssh", "dropbear", self.host_key, path], check=True,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
            self.dropbear = path.read_bytes()
        else:
            # Only a serialization fixture. It cannot be used as a host identity.
            blob = base64.b64decode(self.host_pub.read_bytes().split()[1])
            self.dropbear = blob[:15] + b"\x00\x00\x00\x40" + bytes(32) + blob[-32:]
        self._build_board()

    def tearDown(self):
        self.temporary.cleanup()

    def _build_board(self, archive_entries=None, *, device="akita", release="6.1.2-akita-lab-test",
                     compatible=None):
        soc = "zumapro" if device == "komodo" else "zuma"
        for old in self.board.glob("*.dtb"):
            old.unlink()
        dtb = f"{soc}-{device}.dtb"
        compatible = compatible or f'"google,{soc}-{device}", "google,{soc}"'
        subprocess.run(["dtc", "-I", "dts", "-O", "dtb", "-o", self.board / dtb],
                       input=('/dts-v1/; / { compatible = ' + compatible + '; };').encode(),
                       check=True)
        (self.board / dtb).chmod(0o600)
        (self.board / "Image").write_bytes(
            b"synthetic kernel" + b"\0" * (0x38 - len(b"synthetic kernel")) + b"ARM\x64"
            + b"\0" * 64 + f"Linux version {release} #1\0".encode()
        )
        (self.board / "root.sqfs").write_bytes(b"hsqs" + b"synthetic squashfs bytes")
        shutil.copyfile(self.client_key, self.board / "client")
        shutil.copyfile(self.client_pub, self.board / "client.pub")
        shutil.copyfile(self.host_pub, self.board / "host.pub")
        root = (self.board / "root.sqfs").read_bytes()
        root_spec = f"{len(root)} {hashlib.sha256(root).hexdigest()}\n".encode("ascii")
        entries = archive_entries or [
            ("./init", stat.S_IFREG | 0o755, b"synthetic init"),
            ("./etc/root.spec", stat.S_IFREG | 0o600, root_spec),
            ("./etc/kernel.release", stat.S_IFREG | 0o600, f"{release}\n".encode()),
            ("./etc/host", stat.S_IFREG | 0o600, self.host_key.read_bytes()),
            ("./etc/host.dropbear", stat.S_IFREG | 0o600, self.dropbear),
            ("./root/.ssh/authorized_keys", stat.S_IFREG | 0o600, self.client_pub.read_bytes()),
            ("./var/run", stat.S_IFLNK | 0o777, b"/run"),
        ]
        write_archive(self.board / "initramfs.cpio.lz4", entries)
        for name in board_check.PAYLOADS - {"initramfs.cpio.lz4", "zuma-akita.dtb"}:
            (self.board / name).chmod(0o600)
        refresh_sums(self.board, dtb)

    def test_each_profile_accepts_only_its_own_tree_and_release(self):
        for device, release in (("akita", "7-akita-lab2-test"),
                                ("husky", "7-husky-ram-test"),
                                ("komodo", "7-komodo-ram-test"),
                                ("komodo", "7-komodo-ram-stage1-test")):
            with self.subTest(device=device, release=release):
                self._build_board(device=device, release=release)
                self.assertEqual(board_check.verify_board(self.board, device=device)["release"], release)
                for other in board_check.PROFILES.keys() - {device}:
                    with self.assertRaises(board_check.BoardCheckError):
                        board_check.verify_board(self.board, device=other)
                self._build_board(device=device, release=release,
                                  compatible='"google,zuma-husky", "google,zuma-akita", "google,zuma"')
                with self.assertRaisesRegex(board_check.BoardCheckError, "compatible mismatch"):
                    board_check.verify_board(self.board, device=device)

    def test_renaming_a_tree_cannot_turn_husky_into_akita(self):
        self._build_board(compatible='"google,zuma-husky", "google,zuma"')
        with self.assertRaisesRegex(board_check.BoardCheckError, "compatible mismatch"):
            board_check.verify_board(self.board)

    def test_unmarked_mismatched_or_ambiguous_kernel_is_rejected(self):
        for name in ("7-unnamed", "7-komodo-ram-test", "7-akita-lab2-husky-ram-test"):
            with self.subTest(release=name):
                self._build_board(release=name)
                with self.assertRaisesRegex(board_check.BoardCheckError, "does not match requested device"):
                    board_check.verify_board(self.board)
        with self.assertRaisesRegex(board_check.BoardCheckError, "unsupported board profile"):
            board_check.verify_board(self.board, device="unknown")

    def test_valid_bundle_returns_public_metadata(self):
        result = board_check.verify_board(self.board)
        self.assertEqual(result["root_size"], (self.board / "root.sqfs").stat().st_size)
        self.assertEqual(result["root_sha256"], hashlib.sha256((self.board / "root.sqfs").read_bytes()).hexdigest())
        self.assertEqual(result["release"], "6.1.2-akita-lab-test")
        self.assertEqual(result["client_pub"], self.client_pub.read_text().strip())
        self.assertEqual(result["host_pub"], self.host_pub.read_text().strip())
        self.assertTrue(result["host_key_identity_verified"])
        self.assertEqual({entry.name for entry in self.board.iterdir()}, board_check.EXPECTED_ENTRIES)

    def test_checksum_mismatch_is_rejected(self):
        with (self.board / "Image").open("ab") as image:
            image.write(b"tampered")
        with self.assertRaises(board_check.BoardCheckError):
            board_check.verify_board(self.board)

    def test_root_spec_mismatch_is_rejected_even_with_updated_outer_sum(self):
        entries = [
            ("./init", stat.S_IFREG | 0o755, b"synthetic init"),
            ("./etc/root.spec", stat.S_IFREG | 0o600, b"1 " + b"0" * 64 + b"\n"),
            ("./etc/kernel.release", stat.S_IFREG | 0o600, b"6.1.2-akita-lab-test\n"),
            ("./etc/host", stat.S_IFREG | 0o600, self.host_key.read_bytes()),
            ("./etc/host.dropbear", stat.S_IFREG | 0o600, self.dropbear),
            ("./root/.ssh/authorized_keys", stat.S_IFREG | 0o600, self.client_pub.read_bytes()),
        ]
        self._build_board(entries)
        with self.assertRaises(board_check.BoardCheckError):
            board_check.verify_board(self.board)

    def test_archive_path_traversal_is_rejected(self):
        entries = [
            ("./../outside", stat.S_IFREG | 0o600, b"x"),
            ("./etc/root.spec", stat.S_IFREG | 0o600, b"bad"),
            ("./etc/host.dropbear", stat.S_IFREG | 0o600, self.dropbear),
            ("./root/.ssh/authorized_keys", stat.S_IFREG | 0o600, self.client_pub.read_bytes()),
        ]
        self._build_board(entries)
        with self.assertRaises(board_check.BoardCheckError):
            board_check.verify_board(self.board)

    def test_symlink_payload_is_rejected(self):
        image = self.board / "Image"
        replacement = self.root / "Image.saved"
        image.rename(replacement)
        image.symlink_to(replacement)
        with self.assertRaises(board_check.BoardCheckError):
            board_check.verify_board(self.board)

    def test_client_public_key_must_match_private_and_archive_copy(self):
        other_private, other_public = keypair(self.keys, "other")
        shutil.copyfile(other_public, self.board / "client.pub")
        (self.board / "client.pub").chmod(0o600)
        refresh_sums(self.board)
        with self.assertRaises(board_check.BoardCheckError):
            board_check.verify_board(self.board)

    def test_embedded_host_key_must_match_host_pub_when_decodable(self):
        _, other_public = keypair(self.keys, "other-host")
        shutil.copyfile(other_public, self.board / "host.pub")
        (self.board / "host.pub").chmod(0o600)
        refresh_sums(self.board)
        with self.assertRaises(board_check.BoardCheckError):
            board_check.verify_board(self.board)

    def test_dropbear_public_half_and_format(self):
        result = board_check.verify_board(self.board)
        self.assertTrue(result["dropbear_host_key_identity_verified"])
        original = self.dropbear
        for data in (b"wrong header" + original[-32:], original[:-1] + bytes([original[-1] ^ 1])):
            self.dropbear = data
            self._build_board()
            with self.assertRaises(board_check.BoardCheckError):
                board_check.verify_board(self.board)

    def test_extra_entries_are_rejected(self):
        extra = self.board / "extra"
        extra.write_text("x")
        extra.chmod(0o600)
        with self.assertRaises(board_check.BoardCheckError):
            board_check.verify_board(self.board)

    def test_nonprivate_parent_directory_is_rejected(self):
        self.root.chmod(0o755)
        with self.assertRaises(board_check.BoardCheckError):
            board_check.verify_board(self.board)

    def test_only_approved_image_and_root_lab_hardlinks_are_accepted(self):
        lab = self.root / "lab"
        lab.mkdir(mode=0o700)
        for name in ("Image", "root.sqfs"):
            source = self.board / name
            target = lab / name
            source.rename(target)
            os.link(target, source)
        refresh_sums(self.board)
        self.assertEqual(board_check.verify_board(self.board)["release"], "6.1.2-akita-lab-test")

    def test_hardlink_outside_approved_pair_is_rejected(self):
        duplicate = self.root / "client-copy"
        os.link(self.board / "client", duplicate)
        with self.assertRaises(board_check.BoardCheckError):
            board_check.verify_board(self.board)


if __name__ == "__main__":
    unittest.main(verbosity=2)
