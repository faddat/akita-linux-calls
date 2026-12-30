#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Stage a separate, locked, loopback-only mm-chat-peer-lab crate."""

import os
from pathlib import Path
import shutil
import sys


CORE = Path(__file__).resolve().parents[2] / "core"
RELAY = "https://127.0.0.1:33443/"
LOCAL = f'RelayMode::custom(["{RELAY}".parse::<iroh::RelayUrl>().unwrap()])'
# Both builders keep normal certificate and peer verification. Only this
# private copy can use the ephemeral root in the helper's working directory.
BUILDER = f""".relay_mode({LOCAL})
        .ca_tls_config(iroh::tls::CaTlsConfig::custom_roots([
            std::fs::read("test-root.der").expect("missing fixture CA").into()
        ]))"""
GUARD = """
    if std::env::var_os("MM_PEER_LAB").as_deref() != Some(std::ffi::OsStr::new("loopback"))
        || !std::fs::read_to_string("/proc/net/dev").is_ok_and(|table|
            table.lines().skip(2).map(|line| line.split(':').next().unwrap().trim()).eq(["lo"]))
    {
        return ExitCode::FAILURE;
    }
"""


def replace_once(text, old, new):
    if text.count(old) != 1:
        raise ValueError("review fixture anchors against updated source")
    return text.replace(old, new)


def adapt(name, text):
    # Never change the test modules or the offer, consent and selection logic.
    body, marker, tests = text.partition("#[cfg(test)]")
    if name in ("engine.rs", "peer.rs"):
        body = replace_once(body, ".relay_mode(RelayMode::Default)", BUILDER)
    elif name == "config.rs":
        body = replace_once(body, "let url = RelayMode::Default", f"let url = {LOCAL}")
    elif name == "main.rs":
        anchor = "fn main() -> ExitCode {"
        # The voice watchdog's tests precede main.
        return replace_once(text, anchor, anchor + GUARD)
    if "RelayMode::Default" in body:
        raise ValueError("unexpected default relay")
    return body + marker + tests


def prepare(destination):
    if (
        not destination.is_absolute()
        or destination.parent.resolve(strict=True) != destination.parent
        or destination.is_relative_to(CORE.parents[2])
        or os.path.lexists(destination)
    ):
        raise ValueError("need a new absolute directory outside the repository")
    manifest = replace_once(
        (CORE / "Cargo.toml").read_text(),
        'name = "mm-chat"\npath = "src/main.rs"',
        'name = "mm-chat-peer-lab"\npath = "src/main.rs"',
    )
    manifest = replace_once(
        manifest, 'crate-type = ["rlib", "staticlib"]', 'crate-type = ["rlib"]'
    )
    sources = {}
    for path in (CORE / "src").rglob("*.rs"):
        if path.resolve(strict=True) != path or not path.is_file():
            raise ValueError("unexpected source type")
        name = path.relative_to(CORE / "src").as_posix()
        sources[name] = adapt(name, path.read_text())
    if not {"config.rs", "peer.rs", "engine.rs", "main.rs"} <= sources.keys():
        raise ValueError("incomplete fixture")
    destination.mkdir(mode=0o700)
    try:
        (destination / "Cargo.toml").write_text(manifest)
        (destination / "Cargo.lock").write_bytes((CORE / "Cargo.lock").read_bytes())
        for name, text in sources.items():
            target = destination / "src" / name
            target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            target.write_text(text)
    except BaseException:
        shutil.rmtree(destination)
        raise


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Usage: prepare.py NEW_ABSOLUTE_PRIVATE_DIRECTORY")
    try:
        prepare(Path(sys.argv[1]))
    except (OSError, ValueError):
        sys.exit("FAIL. Check the new directory and review the fixture source anchors.")
    print("Prepared test-only mm-chat-peer-lab sources.")
