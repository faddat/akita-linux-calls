#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Check the Akita recovery pair and rehearse a compact package in temporary files."""
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "native"), str(ROOT / "recovery")]
import check_archive as stock  # noqa: E402
import slots  # noqa: E402
from compact import check_handoff as handoff  # noqa: E402


PARTS = ("boot", "init_boot", "vendor_boot", "vendor_kernel_boot", "dtbo")
INPUTS = {"boot/Image", "boot/zuma-akita.dtb", "boot/initramfs.cpio.lz4"}
PROFILE = {
    "format": "akita-owner-candidate-v1", "slot": "b", "device": stock.BOARD,
    "reference": stock.BUILD, "factory_sha256": stock.FACTORY_SHA256,
    "stock_vbmeta_matches": False, "algorithm": "SHA256_RSA4096",
    "bootloader_acceptance": "untested",
}


def require(ok):
    if not ok:
        raise ValueError


def pinned(path, expected, limit):
    info = handoff.owned(path)
    require(info.st_nlink == 1 and info.st_size <= limit)
    data = path.read_bytes()
    require(len(data) == info.st_size and hashlib.sha256(data).hexdigest() == expected)
    return data


def bundle(args):
    root = args.candidate
    for folder in root, root / "owner", root / "boot", root / "unsigned":
        handoff.owned(folder, directory=True)
    inventory = pinned(root / "SHA256SUMS", args.bundle_sha256, 4096)
    seen = set()
    for line in inventory.decode("ascii").splitlines():
        digest, name = line.split("  ", 1)
        require(name in INPUTS and name not in seen)
        seen.add(name)
        item = root / name
        info = handoff.owned(item)
        require(info.st_nlink == 1 and info.st_size <= 64 << 20)
        with item.open("rb") as stream:
            require(hashlib.file_digest(stream, "sha256").hexdigest() == digest)
    require(seen == INPUTS)
    data = pinned(root / "owner/MANIFEST.json", args.manifest_sha256, 1 << 20)
    index = json.loads(data, object_pairs_hook=slots.unique_object)
    require(all(index[k] == v and type(index[k]) is type(v) for k, v in PROFILE.items()))
    require(index["security_patch"] == stock.OTA_IDENTITY["post-security-patch-level"])
    records = index["images"]
    require(records.keys() == {name + ".img" for name in PARTS})
    for name in PARTS:
        record = records[name + ".img"]
        capacity = slots.SIZES["partition-size:" + name + "_b"]
        require(type(record["size"]) is int and 0 < record["size"] <= capacity)
        require(re.fullmatch(r"[0-9a-f]{64}", record["sha256"]))
        require(record["avb_footer"] is (name in ("boot", "init_boot")))
        if record["avb_footer"]:
            require(record["size"] == capacity)
    return records


def copy_image(source, target, expected):
    # Both names come from PARTS. The only destination is a new file in
    # our disposable directory. Never open a path supplied by the manifest.
    info = handoff.owned(source)
    require(info.st_nlink == 1 and info.st_size == expected["size"])
    with source.open("rb") as reader, target.open("xb") as sink:
        left = info.st_size
        while left:
            block = reader.read(min(left, 1 << 20))
            require(block and sink.write(block) == len(block))
            left -= len(block)
        require(not reader.read(1))
    target.chmod(0o400)
    with target.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    require(target.stat().st_size == expected["size"] and digest == expected["sha256"])


def check_copies(work, records):
    # Read the actual staged files back with the B names. Reject extra
    # files, a missing write, changed bytes, short writes and links.
    require({p.name for p in work.iterdir()} == {part + "_b" for part in PARTS})
    for part in PARTS:
        item = work / (part + "_b")
        record = records[part + ".img"]
        info = handoff.owned(item)
        require(info.st_nlink == 1 and info.st_size == record["size"])
        with item.open("rb") as stream:
            require(hashlib.file_digest(stream, "sha256").hexdigest() == record["sha256"])


def exercise(root, records):
    # Faults affect only our private copies. Exercise the same all-five
    # check after interrupting each copy and after a same-length change.
    with tempfile.TemporaryDirectory(prefix="akita-copies-") as temp:
        work = Path(temp).resolve()
        handoff.owned(work, directory=True)
        for name in PARTS:
            copy_image(root / "owner" / (name + ".img"), work / (name + "_b"), records[name + ".img"])
        check_copies(work, records)
        for name in PARTS:
            path = work / (name + "_b")
            path.chmod(0o600)
            with path.open("r+b") as file:
                file.seek(-1, os.SEEK_END)
                end = file.tell()
                last = file.read(1)
                for replacement in (b"", bytes([last[0] ^ 1])):
                    file.seek(end)
                    file.truncate()
                    file.write(replacement)
                    file.flush()
                    try:
                        check_copies(work, records)
                    except ValueError:
                        pass
                    else:
                        raise ValueError
                file.seek(end)
                file.write(last)
            path.chmod(0o400)
            check_copies(work, records)
            print(f"  {name}_b copy verified. Short and changed copies rejected.", flush=True)


def recovery_pair(factory, ota):
    for path, kind, size, digest in (
        (factory, "factory", stock.FACTORY_SIZE, stock.FACTORY_SHA256),
        (ota, "full OTA", stock.OTA_SIZE, stock.OTA_SHA256),
    ):
        require(handoff.owned(path, public=True).st_size == size)
        report = stock.check_archive(path)
        require(report["kind"] == kind and report["sha256"] == digest and report["size"] == size)
        print(f"Verified local {kind} archive for {stock.BUILD}.", flush=True)


def rehearse(args):
    records = bundle(args)
    recovery_pair(args.factory, args.ota)
    print("Checking owner signatures and the expected stop on a virtual board.", flush=True)
    with tempfile.TemporaryDirectory(prefix="akita-guard-") as temp:
        handoff.run(args, Path(temp).resolve())
    require(bundle(args) == records)
    print("Verified the compact handoff. Rehearsing five local file copies.", flush=True)
    exercise(args.candidate, records)


def main(argv=None):
    parser = handoff.Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("candidate", type=Path, help="Private signed compact Akita directory")
    parser.add_argument("--manifest-sha256", required=True, help="Trusted digest of owner/MANIFEST.json")
    parser.add_argument("--bundle-sha256", required=True, help="Trusted digest of SHA256SUMS")
    for name in ("factory", "ota", "tools"):
        parser.add_argument("--" + name, required=True, type=Path)
    parser.set_defaults(accel=None)
    args = parser.parse_args(argv)

    def interrupt(*_):
        raise KeyboardInterrupt

    previous = signal.signal(signal.SIGTERM, interrupt)
    mask = os.umask(0o077)
    try:
        print("Offline rehearsal. No phone, slot selection or USB commands.", flush=True)
        rehearse(args)
    except (Exception, KeyboardInterrupt):
        print("Stopped. Check the private files, trusted digests, tools and free space.", file=sys.stderr)
        return 1
    finally:
        os.umask(mask)
        signal.signal(signal.SIGTERM, previous)
    print("Offline rehearsal passed. Device state, bootloader acceptance and recovery remain unverified.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
