#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Fetch the small pinned AOSP image tools into a private working directory."""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import shutil
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path


LOCK = Path(__file__).resolve().parent / "toolchain.lock.json"


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path, help="new private tools directory")
    args = parser.parse_args()
    out = args.out.expanduser().absolute()
    if out.exists():
        parser.error(f"refusing to overwrite existing tools directory: {out}")
    lock = json.loads(LOCK.read_text(encoding="utf-8"))
    out.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{out.name}.", dir=out.parent))
    os.chmod(staging, 0o700)
    try:
        for item in lock["files"]:
            request = urllib.request.Request(item["url"], headers={"User-Agent": "akita-offline-boot-tools/1"})
            for attempt in range(5):
                try:
                    with urllib.request.urlopen(request, timeout=60) as response:
                        payload = response.read()
                    break
                except (urllib.error.URLError, TimeoutError) as exc:
                    if attempt == 4:
                        raise RuntimeError(f"download failed for {item['path']}: {exc}") from exc
                    time.sleep(2**attempt)
            data = base64.b64decode(payload.strip(), validate=True) if item["encoding"] == "base64" else payload
            got = digest(data)
            if got != item["sha256"]:
                raise ValueError(f"SHA-256 mismatch for {item['path']}: expected {item['sha256']}, got {got}")
            target = staging / item["path"]
            target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            os.chmod(target.parent, 0o700)
            target.write_bytes(data)
            os.chmod(target, 0o600)
        (staging / "FETCH-MANIFEST.json").write_text(json.dumps(lock, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        os.chmod(staging / "FETCH-MANIFEST.json", 0o600)
        for directory in (path for path in staging.rglob("*") if path.is_dir()):
            os.chmod(directory, 0o700)
        os.rename(staging, out)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    print(f"Fetched and SHA-256 verified {len(lock['files'])} AOSP scripts into {out}")
    print("No kernel sources or AVB keys were fetched; avbtool.py is for read-only image metadata inspection.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
