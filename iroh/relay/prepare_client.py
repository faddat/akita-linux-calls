# SPDX-License-Identifier: GPL-2.0-only
"""Produce a separate loopback-only helper build that trusts the test CA."""

import shutil
import sys
from pathlib import Path

# Production Iroh uses embedded public roots. In a disposable build of the
# exact transport source, replace only the relay trust store and restrict
# all addresses to this fixture. The endpoint-ID handshake is unchanged.
INSERT = """
        .ca_tls_config({
            if !bind.ip().is_loopback()
                || peer.ip_addrs().any(|a| !a.ip().is_loopback())
                || peer.relay_urls().any(|url| url.as_str() != "https://127.0.0.1:33443/")
            {
                return Err("outside_relay_test");
            }
            let der = std::fs::read("test-root.der").map_err(|_| "missing_test_root")?;
            iroh::tls::CaTlsConfig::custom_roots([der.into()])
        })"""


def prepare(source, destination):
    anchor = ".relay_mode(relay)"
    main = (source / "src/main.rs").read_text()
    if main.count(anchor) != 1:
        raise SystemExit(
            "Review the test CA injection against the new transport source"
        )
    destination.mkdir(mode=0o700, parents=True, exist_ok=False)
    shutil.copytree(source / "src", destination / "src")
    shutil.copyfile(source / "Cargo.lock", destination / "Cargo.lock")
    manifest = (source / "Cargo.toml").read_text()
    (destination / "Cargo.toml").write_text(
        manifest + '\n[[bin]]\nname = "akita-iroh-relay-test"\npath = "src/main.rs"\n'
    )
    (destination / "src/main.rs").write_text(main.replace(anchor, anchor + INSERT))


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python3 prepare_client.py NEW_SCRATCH_DIRECTORY")
    prepare(Path(__file__).resolve().parent.parent / "transport", Path(sys.argv[1]))
