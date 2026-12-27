#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Copy a closed list of owner-staged files to a fresh private Linux root."""
import argparse
import hashlib
from pathlib import Path
import re
import runpy

WIFI = tuple(f"brcm/brcmfmac4383-pcie.google,zuma-akita.{ext}"
             for ext in ("bin", "clm_blob", "txt", "txcap_blob"))
BT = ("brcm/BCM.google,zuma-akita.hcd",)


def verified(source, expected):
    manifest = source / "MANIFEST.sha256"
    if (source.is_symlink() or manifest.is_symlink() or not manifest.is_file() or manifest.stat().st_size > 4096
            or (source / "brcm").is_symlink()):
        raise ValueError("Invalid staging directory or manifest")
    entries = {}
    for line in manifest.read_text(encoding="ascii").splitlines():
        item = re.fullmatch(r"([0-9a-f]{64})  (brcm/[^/]+|regulatory\.db(?:\.p7s)?)", line)
        if not item or item[2] not in expected or item[2] in entries:
            raise ValueError("Unexpected firmware manifest entry")
        entries[item[2]] = item[1]
    if set(entries) != set(expected):
        raise ValueError("Incomplete firmware manifest")
    files = {}
    for name in expected:
        path = source / name
        if path.is_symlink() or not path.is_file() or not 0 < path.stat().st_size < 16*1024*1024:
            raise ValueError("Missing or invalid firmware input")
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != entries[name]:
            raise ValueError("Staged firmware digest mismatch")
        files[name] = data
    return files


def regulatory_files(source):
    # This build also accepts a separate copy of the kit via scp. Recheck
    # official digests on the precise bytes to be installed, not just the
    # received manifest. The kernel checks the detached signature on load.
    pins = runpy.run_path(str(Path(__file__).resolve().parents[1] / "wifi/stage_regdb.py"))["SHA256"]
    if set(pins) != {"regulatory.db", "regulatory.db.p7s"}:
        raise ValueError("Unexpected regulatory file list")
    files = verified(source, tuple(pins))
    if any(hashlib.sha256(data).hexdigest() != pins[name] for name, data in files.items()):
        raise ValueError("Unrecognized regulatory database")
    return files


def stage(root, wifi, bluetooth=None, regdb=None):
    if root.resolve() == Path("/") or not (root / "etc/systemd/system/akita-access.service").is_file():
        raise ValueError("Expected a fresh staged root")
    dst = root / "usr/lib/firmware/updates"
    if dst.resolve() != root.resolve() / "usr/lib/firmware/updates" or dst.exists():
        raise ValueError("Destination must be fresh and below the staged root")
    inputs = verified(wifi, WIFI)
    if bluetooth is not None:
        inputs.update(verified(bluetooth, BT))
    if regdb is not None:
        inputs.update(regulatory_files(regdb))
    (dst / "brcm").mkdir(mode=0o755, parents=True)
    for name, data in inputs.items():
        file = dst / name
        with file.open("xb") as stream:
            stream.write(data)
        file.chmod(0o644)
    print(f"Staged {len(inputs)} firmware directory files. Do not distribute this root.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("wifi", type=Path)
    parser.add_argument("bluetooth", type=Path, nargs="?")
    parser.add_argument("regdb", type=Path, nargs="?")
    args = parser.parse_args()
    stage(args.root, args.wifi, args.bluetooth, args.regdb)
