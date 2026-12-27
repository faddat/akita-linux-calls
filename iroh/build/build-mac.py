#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Build the macOS Iroh helper offline with netwatch's socket-free monitor."""

import argparse
import hashlib
import io
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import tomllib

TRANSPORT = Path(__file__).resolve().parents[1] / "transport"
CRATE = "netwatch-0.20.3"
CHECKSUM = "e3e277344dc7e07c1e91ed254bf5cbc944feb2ab523caa9a7067de21ac6a0c18"
LOCK_ENTRY = '[[package]]\nname = "netwatch"\nversion = "0.20.3"\n'
REGISTRY = (
    'source = "registry+https://github.com/rust-lang/crates.io-index"\n'
    f'checksum = "{CHECKSUM}"\n'
)
PATCH = '\n[patch.crates-io]\nnetwatch = { path = "../polling-netwatch" }\n'


def local_lock(lock):
    """Only the local path package loses its registry source and checksum."""
    if lock.count('name = "netwatch"\n') != 1 or lock.count(LOCK_ENTRY + REGISTRY) != 1:
        raise ValueError(
            "Expected one pinned netwatch 0.20.3 registry entry in Cargo.lock"
        )
    return lock.replace(LOCK_ENTRY + REGISTRY, LOCK_ENTRY)


def polling_source(archive, dest):
    # Verify the same bytes we unpack. Never use or edit registry/src.
    data = archive.read_bytes()
    if hashlib.sha256(data).hexdigest() != CHECKSUM:
        raise ValueError(f"Unexpected SHA-256 for {CRATE}.crate")
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as package:
        package.extractall(dest, filter="data")
    crate = dest / CRATE
    monitor = crate / "src/netmon"
    shutil.copyfile(monitor / "noop.rs", monitor / "bsd.rs")
    crate.rename(dest / "polling-netwatch")


def prepare(work, cargo_home):
    lock = (TRANSPORT / "Cargo.lock").read_text()
    patched = local_lock(lock)
    registry = cargo_home / "registry"
    archives = list((registry / "cache").glob(f"index.crates.io-*/{CRATE}.crate"))
    if len(archives) != 1:
        raise ValueError(f"Expected one cached crates.io archive for {CRATE}")
    archive = archives[0]
    polling_source(archive, work)

    # Copy only public sparse index data and locked archives into a private
    # Cargo home. Cargo will report any missing host dependency offline.
    key = archive.parent.name
    private = work / "cargo/registry"
    shutil.copytree(registry / "index" / key, private / "index" / key)
    cache = private / "cache" / key
    cache.mkdir(parents=True)
    for pkg in tomllib.loads(lock)["package"]:
        if "checksum" not in pkg or pkg["name"] == "netwatch":
            continue
        name = f"{pkg['name']}-{pkg['version']}.crate"
        source = archive.parent / name
        if source.is_file():
            shutil.copyfile(source, cache / name)

    project = work / "transport"
    project.mkdir()
    (project / "Cargo.toml").write_text((TRANSPORT / "Cargo.toml").read_text() + PATCH)
    (project / "Cargo.lock").write_text(patched)
    shutil.copytree(TRANSPORT / "src", project / "src")
    return project


def build(out):
    if sys.platform != "darwin":
        raise ValueError("Run this native build on macOS")
    out.mkdir(mode=0o700, parents=True, exist_ok=True)
    binary = out / "akita-iroh"
    if os.path.lexists(binary):
        raise ValueError("Choose an output directory without an existing akita-iroh")
    cargo_home = Path(os.environ.get("CARGO_HOME", Path.home() / ".cargo")).resolve()
    with tempfile.TemporaryDirectory(dir=out, prefix=".iroh-build-") as temp:
        work = Path(temp)
        project = prepare(work, cargo_home)
        target = work / "target"
        env = dict(
            os.environ,
            CARGO_HOME=str(work / "cargo"),
            CARGO_NET_OFFLINE="true",
            CARGO_TARGET_DIR=str(target),
            TMPDIR=str(work),
            RUSTUP_AUTO_INSTALL="0",
            CLANG_MODULE_CACHE_PATH=str(work / "clang"),
            CARGO_PROFILE_RELEASE_STRIP="symbols",
        )
        host = subprocess.check_output(
            ["rustc", "--print", "host-tuple"], text=True, cwd=project, env=env
        ).strip()
        if host not in ("aarch64-apple-darwin", "x86_64-apple-darwin"):
            raise ValueError("Select a native macOS Rust toolchain")
        flags = [
            "--locked",
            "--offline",
            "--release",
            "--target",
            host,
            "--jobs",
            "2",
            "--bin",
            "akita-iroh",
        ]
        for command in ("build", "test"):
            subprocess.run(["cargo", command, *flags], cwd=project, env=env, check=True)
        # Atomic publication with no overwrite, including concurrent builds.
        os.link(target / host / "release/akita-iroh", binary)
    print(hashlib.sha256(binary.read_bytes()).hexdigest(), binary)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output_directory", type=Path)
    args = parser.parse_args()
    try:
        build(args.output_directory.resolve())
    except (
        OSError,
        ValueError,
        tarfile.TarError,
        subprocess.CalledProcessError,
    ) as error:
        sys.exit(f"Offline build failed. {error}")
