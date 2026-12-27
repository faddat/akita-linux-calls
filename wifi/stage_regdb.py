#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Verify and stage the pinned upstream wireless regulatory database offline."""

from __future__ import annotations

import argparse
import base64
import hashlib
import os
from pathlib import Path
import shutil
import ssl
import stat
import subprocess


# Debian trixie/main wireless-regdb 2026.09.03-1~deb13u1, upstream pair.
SHA256 = {
    "regulatory.db": "7e236caecd939c8ec98be4870bf30422f28ffef2565a38aaaa2d9ddabd0c2641",
    "regulatory.db.p7s": "50332f0db09b8bcc719235ec4985c27377f2cc2f42abb7b5dcf951866c5a888a",
}
# linux-omamobile 03014b76eb5179e5058bca601d03c3125556d1b6, net/wireless/certs/wens.hex
WENS_DER_SHA256 = "eeb049594eb3a83e50bfb6782e7fdf9e96fbd5c2954a0bbb0931cd55321d0bcf"
MAX_BYTES = 64 * 1024


def _read(path: Path) -> bytes:
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError(f"Expected a regular file for {path.name}")
        data = stream.read(MAX_BYTES + 1)
    if not 0 < len(data) <= MAX_BYTES:
        raise ValueError(f"Unexpected size for {path.name}")
    return data


def _canonical_certificate(pem: bytes) -> bytes:
    lines = pem.strip().splitlines()
    if (len(lines) < 3 or lines[0] != b"-----BEGIN CERTIFICATE-----"
            or lines[-1] != b"-----END CERTIFICATE-----"):
        raise ValueError("Expected one PEM certificate")
    der = base64.b64decode(b"".join(lines[1:-1]), validate=True)
    if hashlib.sha256(der).hexdigest() != WENS_DER_SHA256:
        raise ValueError("Wrong regulatory database signer certificate")
    return ssl.DER_cert_to_PEM_cert(der).encode("ascii")


def _write(path: Path, data: bytes) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(data)


def _verify_cms(output: Path, certificate: Path, content: bytes) -> None:
    # The CMS embeds a certificate. Only the separately pinned signer may verify.
    result = subprocess.run(
        [
            "openssl", "cms", "-verify", "-binary", "-inform", "DER",
            "-in", str(output / "regulatory.db.p7s"),
            "-content", str(output / "regulatory.db"),
            "-nointern", "-certfile", str(certificate), "-CAfile", str(certificate),
            "-no-CApath", "-no-CAstore",
        ],
        stdin=subprocess.DEVNULL, capture_output=True, timeout=30, check=False,
    )
    if result.returncode or result.stdout != content:
        raise ValueError("Detached CMS verification failed with the pinned signer")


def stage(source: Path, certificate: Path, output: Path) -> dict[str, str]:
    """Create a private directory with exactly the verified pair and its manifest."""
    if source.is_symlink() or not source.is_dir():
        raise ValueError("Expected a directory containing both regulatory files")
    payload = {}
    for filename, expected in SHA256.items():
        data = _read(source / filename)
        if hashlib.sha256(data).hexdigest() != expected:
            raise ValueError(f"SHA-256 mismatch for {filename}")
        payload[filename] = data
    pem = _canonical_certificate(_read(certificate))

    # Exclusive mkdir is outside the cleanup block. Never remove an existing path.
    output.mkdir(mode=0o700)
    try:
        for filename, data in payload.items():
            _write(output / filename, data)
        cert = output / ".signer.pem"
        _write(cert, pem)
        _verify_cms(output, cert, payload["regulatory.db"])
        cert.unlink()
        manifest = "".join(f"{digest}  {name}\n" for name, digest in SHA256.items())
        _write(output / "MANIFEST.sha256", manifest.encode("ascii"))
    except BaseException:
        shutil.rmtree(output)
        raise
    return SHA256.copy()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input_dir", type=Path, help="contains regulatory.db and regulatory.db.p7s")
    parser.add_argument("wens_pem", type=Path, help="one PEM certificate from the pinned kernel")
    parser.add_argument("output_dir", type=Path, help="new directory under an existing private parent")
    args = parser.parse_args()
    try:
        stage(args.input_dir, args.wens_pem, args.output_dir)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(1, f"Cannot stage regulatory database. {error}\n")
    print(f"Verified the signed regulatory database and staged it in {args.output_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
