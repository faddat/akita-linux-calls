#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Offline integrity/privacy checks for a private Pixel board bundle."""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import BinaryIO


# Markers also select the per-device USB receiver in native/init.
PROFILES = {
    "akita": ("zuma", "-akita-lab"),
    "husky": ("zuma", "-husky-ram-"),
    "komodo": ("zumapro", "-komodo-ram-"),
}


def matches_release(device: str, release: str) -> bool:
    return device in PROFILES and [
        name for name, (_, marker) in PROFILES.items() if marker in release
    ] == [device]


PAYLOADS = {
    "Image",
    "zuma-akita.dtb",
    "root.sqfs",
    "client",
    "client.pub",
    "host.pub",
    "initramfs.cpio.lz4",
}
EXPECTED_ENTRIES = PAYLOADS | {"SHA256SUMS"}
MAX_CPIO_BYTES = 128 * 1024 * 1024
MAX_CPIO_NAME_BYTES = 4096
MAX_CPIO_FILE_BYTES = 64 * 1024 * 1024
RELEASE_RE = re.compile(r"^[A-Za-z0-9.+_-]{1,128}$")


class BoardCheckError(ValueError):
    """A board bundle failed an offline integrity or privacy check."""


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _private_regular(path: Path, *, owner: int, allowed_link: Path | None = None) -> os.stat_result:
    try:
        info = path.lstat()
    except OSError as exc:
        raise BoardCheckError(f"cannot inspect required file {path.name}") from exc
    if not stat.S_ISREG(info.st_mode):
        raise BoardCheckError(f"{path.name} must be a regular file, not a symlink or special file")
    if info.st_uid != owner:
        raise BoardCheckError(f"{path.name} has a different owner from its board directory")
    if info.st_nlink != 1:
        if allowed_link is None or info.st_nlink != 2:
            raise BoardCheckError(f"{path.name} has unexpected hard links")
        try:
            linked = allowed_link.lstat()
            linked_directory = allowed_link.parent.lstat()
        except OSError as exc:
            raise BoardCheckError(f"{path.name} has an unexpected hard link") from exc
        if (
            not stat.S_ISREG(linked.st_mode)
            or not stat.S_ISDIR(linked_directory.st_mode)
            or stat.S_IMODE(linked_directory.st_mode) & 0o077
            or linked_directory.st_uid != owner
            or not os.path.samefile(path, allowed_link)
        ):
            raise BoardCheckError(f"{path.name} is hard-linked outside its approved sibling")
    if stat.S_IMODE(info.st_mode) & 0o077:
        raise BoardCheckError(f"{path.name} is accessible by group or other users")
    return info


def _normalize_public_key(text: bytes, label: str) -> tuple[str, str]:
    try:
        lines = [line for line in text.decode("ascii").splitlines() if line.strip()]
    except UnicodeDecodeError as exc:
        raise BoardCheckError(f"{label} is not ASCII public-key text") from exc
    if len(lines) != 1:
        raise BoardCheckError(f"{label} must contain exactly one public key")
    fields = lines[0].split()
    if len(fields) < 2 or fields[0] != "ssh-ed25519":
        raise BoardCheckError(f"{label} must contain one ssh-ed25519 key")
    try:
        decoded = base64.b64decode(fields[1], validate=True)
    except (ValueError, base64.binascii.Error) as exc:
        raise BoardCheckError(f"{label} has invalid base64 key data") from exc
    if not decoded:
        raise BoardCheckError(f"{label} has empty key data")
    return fields[0], fields[1]


def _read_sums(path: Path, payloads=PAYLOADS) -> dict[str, str]:
    try:
        lines = path.read_text(encoding="ascii").splitlines()
    except (OSError, UnicodeDecodeError) as exc:
        raise BoardCheckError("SHA256SUMS is not readable ASCII") from exc
    result: dict[str, str] = {}
    for line in lines:
        fields = line.split("  ")
        if len(fields) != 2:
            raise BoardCheckError("SHA256SUMS has a malformed record")
        digest, name = fields
        if not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise BoardCheckError("SHA256SUMS has an invalid SHA-256 value")
        if name not in payloads or "/" in name or name in (".", ".."):
            raise BoardCheckError("SHA256SUMS contains an unsafe or unknown filename")
        if name in result:
            raise BoardCheckError("SHA256SUMS contains a duplicate filename")
        result[name] = digest
    if set(result) != payloads:
        raise BoardCheckError("SHA256SUMS must list exactly the seven board payloads")
    return result


def _safe_archive_path(name: str) -> str:
    if not name or name.startswith("/") or "\0" in name:
        raise BoardCheckError("initramfs contains an absolute or empty path")
    components: list[str] = []
    for part in name.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            raise BoardCheckError("initramfs contains a path traversal component")
        components.append(part)
    if not components:
        return "/"
    return "/" + "/".join(components)


def _safe_symlink(path: str, target: str) -> None:
    if not target or "\0" in target:
        raise BoardCheckError("initramfs contains an empty or invalid symlink target")
    if target.startswith("/"):
        base: list[str] = []
    else:
        base = [part for part in path.rsplit("/", 1)[0].split("/") if part]
    for part in target.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            if not base:
                raise BoardCheckError("initramfs contains a symlink escaping its root")
            base.pop()
        else:
            base.append(part)


class _CpioReader:
    def __init__(self, stream: BinaryIO):
        self.stream = stream
        self.count = 0

    def read(self, size: int) -> bytes:
        if size < 0 or self.count + size > MAX_CPIO_BYTES:
            raise BoardCheckError("decompressed initramfs exceeds the safety limit")
        data = self.stream.read(size)
        self.count += len(data)
        return data

    def exact(self, size: int, label: str) -> bytes:
        data = self.read(size)
        if len(data) != size:
            raise BoardCheckError(f"initramfs has a truncated {label}")
        return data

    def padding(self) -> None:
        amount = (-self.count) % 4
        if amount and any(self.exact(amount, "alignment padding")):
            raise BoardCheckError("initramfs has nonzero cpio alignment padding")


def _parse_newc(stream: BinaryIO) -> dict[str, bytes | None]:
    reader = _CpioReader(stream)
    selected: dict[str, bytes | None] = {}
    seen: set[str] = set()
    trailer = False
    while True:
        header = reader.read(110)
        if not header:
            break
        if len(header) != 110:
            raise BoardCheckError("initramfs has a truncated newc header")
        if header[:6] != b"070701":
            raise BoardCheckError("initramfs is not a newc cpio archive")
        try:
            if not re.fullmatch(rb"[0-9A-Fa-f]{104}", header[6:]):
                raise ValueError("unexpected characters in header")
            fields = [int(header[6 + 8 * i : 14 + 8 * i], 16) for i in range(13)]
        except ValueError as exc:
            raise BoardCheckError("initramfs has an invalid newc header") from exc
        mode, file_size, name_size = fields[1], fields[6], fields[11]
        if name_size < 1 or name_size > MAX_CPIO_NAME_BYTES:
            raise BoardCheckError("initramfs has an invalid cpio filename length")
        if file_size > MAX_CPIO_FILE_BYTES:
            raise BoardCheckError("initramfs contains an oversized cpio entry")
        name_bytes = reader.exact(name_size, "cpio filename")
        if name_bytes[-1:] != b"\0" or b"\0" in name_bytes[:-1]:
            raise BoardCheckError("initramfs has an invalid cpio filename")
        try:
            archive_name = name_bytes[:-1].decode("utf-8", "strict")
        except UnicodeDecodeError as exc:
            raise BoardCheckError("initramfs filename is not valid UTF-8") from exc
        reader.padding()
        if archive_name == "TRAILER!!!":
            if file_size:
                raise BoardCheckError("initramfs trailer has unexpected data")
            trailer = True
            break
        normalized = _safe_archive_path(archive_name)
        if normalized in seen:
            raise BoardCheckError("initramfs contains duplicate paths")
        seen.add(normalized)
        kind = stat.S_IFMT(mode)
        keep = normalized in {
            "/init",
            "/etc/root.spec",
            "/root/.ssh/authorized_keys",
            "/etc/host",
            "/etc/host.dropbear",
            "/etc/kernel.release",
        }
        if kind == stat.S_IFLNK:
            payload = reader.exact(file_size, "symlink target")
            try:
                _safe_symlink(normalized, payload.decode("utf-8", "strict"))
            except UnicodeDecodeError as exc:
                raise BoardCheckError("initramfs symlink target is not valid UTF-8") from exc
            if keep:
                raise BoardCheckError("a required initramfs file is a symlink")
        elif kind in (stat.S_IFREG, 0):
            if keep:
                if normalized == "/init" and (file_size == 0 or not mode & 0o111):
                    raise BoardCheckError("initramfs /init must be a nonempty executable regular file")
                selected[normalized] = reader.exact(file_size, "required file")
            else:
                # Discard in bounded chunks without writing archive contents to disk.
                remaining = file_size
                while remaining:
                    chunk = reader.exact(min(remaining, 1024 * 1024), "cpio file data")
                    remaining -= len(chunk)
        else:
            if keep:
                raise BoardCheckError("a required initramfs file is not regular")
            remaining = file_size
            while remaining:
                chunk = reader.exact(min(remaining, 1024 * 1024), "cpio entry data")
                remaining -= len(chunk)
        reader.padding()
    if not trailer:
        raise BoardCheckError("initramfs is missing the newc trailer")
    while reader.count < MAX_CPIO_BYTES:
        tail = reader.read(min(1024 * 1024, MAX_CPIO_BYTES - reader.count))
        if not tail:
            break
        if any(tail):
            raise BoardCheckError("initramfs has nonzero data after the cpio trailer")
    if reader.count == MAX_CPIO_BYTES and stream.read(1):
        raise BoardCheckError("decompressed initramfs exceeds the safety limit")
    required = {
        "/init",
        "/etc/root.spec",
        "/root/.ssh/authorized_keys",
        "/etc/host",
        "/etc/host.dropbear",
        "/etc/kernel.release",
    }
    if not required.issubset(selected):
        raise BoardCheckError("initramfs is missing a required root or SSH identity file")
    return selected


def _read_initramfs(path: Path, lz4: str) -> dict[str, bytes | None]:
    try:
        process = subprocess.Popen(
            [lz4, "-d", "-c", str(path)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
    except OSError as exc:
        raise BoardCheckError("could not start lz4 for initramfs verification") from exc
    assert process.stdout is not None
    try:
        records = _parse_newc(process.stdout)
        process.stdout.close()
        if process.stderr is not None:
            process.stderr.read()
        code = process.wait(timeout=30)
    except BaseException:
        process.kill()
        process.wait()
        raise
    finally:
        if process.stdout is not None and not process.stdout.closed:
            process.stdout.close()
        if process.stderr is not None and not process.stderr.closed:
            process.stderr.close()
    if code != 0:
        # Do not echo decompressor stderr: it may include private path details.
        raise BoardCheckError("lz4 could not decode initramfs")
    return records


def _derive_public(private_path: Path, ssh_keygen: str, label: str) -> tuple[str, str]:
    try:
        result = subprocess.run(
            [ssh_keygen, "-y", "-P", "", "-f", str(private_path)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=15,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise BoardCheckError(f"could not derive {label} public identity") from exc
    if result.returncode != 0:
        raise BoardCheckError(f"could not derive {label} public identity")
    return _normalize_public_key(result.stdout, label)


def _host_key_matches(private: bytes, expected: tuple[str, str], temp_parent: Path) -> bool:
    # This format is pinned to the Dropbear Ed25519 files generated by
    # build-initramfs.sh. Compare only the stored public field when running
    # on hosts without dropbearkey. SSH still authenticates the live peer.
    header = b"\x00\x00\x00\x0bssh-ed25519"
    blob = base64.b64decode(expected[1], validate=True)
    if len(blob) != len(header) + 4 + 32 or not blob.startswith(header + b"\x00\x00\x00\x20"):
        raise BoardCheckError("invalid Ed25519 public key")
    if len(private) != len(header) + 4 + 64 or not private.startswith(header + b"\x00\x00\x00\x40"):
        raise BoardCheckError("unexpected Dropbear key format")
    if private[-32:] != blob[-32:]:
        raise BoardCheckError("embedded Dropbear host key does not match host.pub")
    dropbearkey = shutil.which("dropbearkey")
    if dropbearkey:
        with tempfile.TemporaryDirectory(prefix=".board-key-check-", dir=temp_parent) as temporary:
            key_path = Path(temporary) / "host-key"
            with key_path.open("xb") as target:
                os.chmod(key_path, 0o600)
                target.write(private)
            try:
                checked = subprocess.run([dropbearkey, "-y", "-f", str(key_path)], timeout=15, check=True,
                                         stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            except (OSError, subprocess.SubprocessError) as exc:
                raise BoardCheckError("could not inspect embedded Dropbear key") from exc
            lines = [row for row in checked.stdout.splitlines() if row.startswith(b"ssh-ed25519 ")]
            if len(lines) != 1 or _normalize_public_key(lines[0], "Dropbear key") != expected:
                raise BoardCheckError("Dropbear host identity mismatch")
    return True


def _derive_public_from_bytes(private: bytes, expected: tuple[str, str], temp_parent: Path, label: str) -> bool:
    ssh_keygen = shutil.which("ssh-keygen")
    if ssh_keygen is None:
        raise BoardCheckError("ssh-keygen is required to verify the embedded host key")
    with tempfile.TemporaryDirectory(prefix=".board-key-check-", dir=temp_parent) as temporary:
        key_path = Path(temporary) / "host-openssh-key"
        key_path.write_bytes(private)
        os.chmod(key_path, 0o600)
        identity = _derive_public(key_path, ssh_keygen, label)
    if identity != expected:
        raise BoardCheckError("embedded OpenSSH host key does not match host.pub")
    return True


def verify_board(path: Path, *, device: str = "akita") -> dict:
    """Verify one private board directory without extracting its initramfs.

    The returned mapping contains only root metadata and public key text; it
    never includes private key bytes or decompressed archive contents.
    """
    if device not in PROFILES:
        raise BoardCheckError("unsupported board profile")
    soc = PROFILES[device][0]
    dtb_name = f"{soc}-{device}.dtb"
    payloads = (PAYLOADS - {"zuma-akita.dtb"}) | {dtb_name}
    entries_expected = payloads | {"SHA256SUMS"}
    board = Path(path).expanduser().absolute()
    try:
        board_info = board.lstat()
    except OSError as exc:
        raise BoardCheckError("board directory cannot be inspected") from exc
    if board_info.st_uid != os.getuid():
        raise BoardCheckError("board must be owned by the current user")
    if not stat.S_ISDIR(board_info.st_mode):
        raise BoardCheckError("board path must be a real directory, not a symlink")
    if stat.S_IMODE(board_info.st_mode) & 0o077:
        raise BoardCheckError("board directory is accessible by group or other users")
    try:
        parent_info = board.parent.lstat()
    except OSError as exc:
        raise BoardCheckError("board parent directory cannot be inspected") from exc
    if (
        not stat.S_ISDIR(parent_info.st_mode)
        or stat.S_IMODE(parent_info.st_mode) & 0o077
        or parent_info.st_uid != board_info.st_uid
    ):
        raise BoardCheckError("board parent must be a private directory owned with the board")
    try:
        entries = list(board.iterdir())
    except OSError as exc:
        raise BoardCheckError("board directory cannot be listed") from exc
    names = {entry.name for entry in entries}
    if names != entries_expected or len(entries) != len(entries_expected):
        raise BoardCheckError("board directory must contain exactly seven payloads and SHA256SUMS")
    files: dict[str, Path] = {}
    for name in sorted(entries_expected):
        file_path = board / name
        approved_link = board.parent / "lab" / name if name in {"Image", "root.sqfs"} else None
        _private_regular(file_path, owner=board_info.st_uid, allowed_link=approved_link)
        files[name] = file_path
    sums = _read_sums(files["SHA256SUMS"], payloads)
    for name, expected in sums.items():
        if _sha256(files[name]) != expected:
            raise BoardCheckError(f"SHA-256 mismatch for {name}")
    with files["Image"].open("rb") as image:
        image.seek(0x38)
        if image.read(4) != b"ARM\x64":
            raise BoardCheckError("Image is not an arm64 Linux Image")
    with files[dtb_name].open("rb") as dtb:
        if dtb.read(4) != b"\xd0\x0d\xfe\xed":
            raise BoardCheckError(f"{dtb_name} is not a flattened device tree")
    with files["root.sqfs"].open("rb") as root:
        if root.read(4) != b"hsqs":
            raise BoardCheckError("root.sqfs has no little-endian SquashFS v4 magic")

    client_public = files["client.pub"].read_bytes()
    client_identity = _normalize_public_key(client_public, "client.pub")
    ssh_keygen = shutil.which("ssh-keygen")
    if ssh_keygen is None:
        raise BoardCheckError("ssh-keygen is required to verify client")
    if _derive_public(files["client"], ssh_keygen, "client") != client_identity:
        raise BoardCheckError("client private key does not match client.pub")

    host_public = files["host.pub"].read_bytes()
    host_identity = _normalize_public_key(host_public, "host.pub")
    lz4 = shutil.which("lz4")
    if lz4 is None:
        raise BoardCheckError("lz4 is required to verify initramfs")
    selected = _read_initramfs(files["initramfs.cpio.lz4"], lz4)

    root_size = files["root.sqfs"].stat().st_size
    root_digest = sums["root.sqfs"]
    root_spec = selected["/etc/root.spec"]
    assert isinstance(root_spec, bytes)
    match = re.fullmatch(rb"([0-9]{1,20}) ([0-9a-f]{64})\n?", root_spec)
    if match is None or int(match.group(1)) != root_size or match.group(2).decode("ascii") != root_digest:
        raise BoardCheckError("initramfs /etc/root.spec does not match root.sqfs")

    authorized = selected["/root/.ssh/authorized_keys"]
    assert isinstance(authorized, bytes)
    if _normalize_public_key(authorized, "initramfs authorized_keys") != client_identity:
        raise BoardCheckError("initramfs authorized_keys does not match client.pub")

    embedded_openssh_host = selected["/etc/host"]
    assert isinstance(embedded_openssh_host, bytes)
    if len(embedded_openssh_host) < 64:
        raise BoardCheckError("embedded OpenSSH host key is empty or truncated")
    host_verified = _derive_public_from_bytes(embedded_openssh_host, host_identity, board.parent, "embedded host")
    embedded_dropbear_host = selected["/etc/host.dropbear"]
    assert isinstance(embedded_dropbear_host, bytes)
    if len(embedded_dropbear_host) < 32:
        raise BoardCheckError("embedded Dropbear host key is empty or truncated")
    dropbear_host_verified = _host_key_matches(embedded_dropbear_host, host_identity, board.parent)
    release_data = selected["/etc/kernel.release"]
    assert isinstance(release_data, bytes)
    try:
        candidate = release_data.decode("ascii").strip()
    except UnicodeDecodeError as exc:
        raise BoardCheckError("initramfs kernel.release is not ASCII") from exc
    if not RELEASE_RE.fullmatch(candidate):
        raise BoardCheckError("initramfs kernel.release has an unsafe format")
    needle = b"Linux version " + candidate.encode("ascii") + b" "
    with files["Image"].open("rb") as image:
        if needle not in image.read():
            raise BoardCheckError("initramfs kernel.release does not match Image")
    if not matches_release(device, candidate):
        raise BoardCheckError("kernel release does not match requested device")
    fdtget = shutil.which("fdtget")
    if not fdtget:
        raise BoardCheckError(f"{device} verification requires fdtget")
    probe = subprocess.run([fdtget, "-ts", files[dtb_name], "/", "compatible"],
                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    expected = [f"google,{soc}-{device}".encode("ascii"), f"google,{soc}".encode("ascii")]
    if probe.returncode or probe.stdout.split() != expected:
        raise BoardCheckError(f"{device} DTB compatible mismatch")
    release = candidate

    return {
        "root_size": root_size,
        "root_sha256": root_digest,
        "host_pub": host_public.decode("ascii").strip(),
        "client_pub": client_public.decode("ascii").strip(),
        "release": release,
        "host_key_identity_verified": host_verified,
        "dropbear_host_key_identity_verified": dropbear_host_verified,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("board", type=Path, help="private board directory to check")
    parser.add_argument("--device", choices=tuple(PROFILES), default="akita")
    args = parser.parse_args(argv)
    try:
        result = verify_board(args.board, device=args.device)
    except BoardCheckError as exc:
        print(f"board-check: rejected ({exc})", file=sys.stderr)
        return 1
    summary = {
        "status": "verified",
        "root_size": result["root_size"],
        "root_sha256": result["root_sha256"],
        "release": result["release"],
        "host_key_identity_verified": result["host_key_identity_verified"],
        "dropbear_host_key_identity_verified": result["dropbear_host_key_identity_verified"],
    }
    print(json.dumps(summary, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
