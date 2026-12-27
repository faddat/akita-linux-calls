#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Prepare or verify a private offline Akita slot-B candidate for an unlocked lab device."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import zipfile

BOOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BOOT.parent / "recovery"))
import check_archive as archive  # noqa: E402

SIZES = {"boot": 64 << 20, "init_boot": 8 << 20, "vendor_boot": 64 << 20,
         "vendor_kernel_boot": 64 << 20, "dtbo": 16 << 20}
CHAIN = {"boot": 2, "init_boot": 4}
IMAGES = {name + ".img" for name in SIZES}
INDEX = 1796428800
PATCH = "2026-12-05"
OS_FIELD = (17 << 25) | (26 << 4) | 12
TOOLS = {
    "system/external/avb/avbtool.py": "1aa6f2b462aa67aa3fdf488bee83ab517de8ad9d8228c7b45c35267ab2cf6781",
    "system/tools/mkbootimg/unpack_bootimg.py": "06b54dd9a07c5281778e29e234e76f6e3faee8bf0c904a5ef88fdee30eeed12e",
}


class Rejected(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise Rejected(message)


def digest(path):
    with path.open("rb") as stream:
        return archive.sha256_file(stream)


def private(path, *, directory=False):
    info = path.lstat()
    permitted = stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode) and info.st_nlink == 1
    require(permitted and info.st_uid == os.getuid() and not info.st_mode & 0o077,
            "Require owner-only real directories and single-link regular files")


def run(work, *args):
    # Avoid invocation logs, interactive key prompts, external config overrides
    # and avbtool's optional sibling executable. Only pinned scripts are staged.
    env = {"PATH": os.environ["PATH"], "LC_ALL": "C", "TMPDIR": str(work)}
    try:
        return subprocess.run(args, cwd=work, env=env, stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=180, check=True).stdout
    except (OSError, subprocess.SubprocessError) as exc:
        label = Path(args[3]).name if args[0] == sys.executable else args[0]
        action = args[4] if label == "avbtool.py" else ""
        raise Rejected(f"{label} {action} failed".replace("  ", " ")) from exc


def avb(work, *args):
    return run(work, sys.executable, "-I", "-B", work / "avbtool.py", *args)


def info(work, path):
    return avb(work, "info_image", "--image", path)


def fields(text):
    return dict(re.findall(r"^\s*([\w ()]+):[ \t]+(.+)$", text, re.M))


def descriptor(text, kind, name):
    pattern = rf"^    {kind} descriptor:\n((?:      [^\n]+\n)+)"
    matches = [fields(part) for part in re.findall(pattern, text, re.M)
               if fields(part).get("Partition Name") == name]
    require(len(matches) == 1, f"Missing or duplicate descriptor for {name}")
    return matches[0]


def avb_header(text):
    metadata = fields(text.split("Descriptors:\n", 1)[0])
    require(metadata.get("Algorithm") == "SHA256_RSA4096" and metadata.get("Flags") == "0"
            and metadata.get("Rollback Index") == str(INDEX)
            and metadata.get("Rollback Index Location") == "0", "Unexpected AVB algorithm, flags or rollback")
    return metadata


def child(text, name, *, source=None):
    header = avb_header(text)
    require(header.get("Footer version") == "1.0" and header.get("Image size") == f"{SIZES[name]} bytes",
            f"Unexpected {name} footer or partition size")
    desc = descriptor(text, "Hash", name)
    require(text.count(" descriptor:") == 1 and desc["Hash Algorithm"] == "sha256" and desc["Flags"] == "0"
            and desc["Image Size"] == header["Original image size"], "Unexpected child hash descriptor")
    props = re.findall(r"^    Prop: (.+) -> '(.+)'$", text, re.M)
    expected = [(f"com.android.build.{name}.os_version", "17"),
                (f"com.android.build.{name}.security_patch", PATCH)]
    # Only the pinned factory archive is a Google release build. Do not copy
    # Google's build identity to the Linux candidate.
    if source is None:
        identity = f"google/akita/akita:17/{archive.BUILD}/{archive.INCREMENTAL}:user/release-keys"
        expected.append((f"com.android.build.{name}.fingerprint", identity))
    require(sorted(props) == sorted(expected), "Unexpected AVB build properties")
    if source is not None:
        require(desc["Image Size"] == f"{source.stat().st_size} bytes" and desc["Salt"] == digest(source),
                "Unexpected original payload size or salt")
    return header["Public key (sha1)"]  # AOSP display field, never used to authenticate an owner key.


def android_header(data, name):
    magic, kernel, ramdisk, os_field, size = struct.unpack_from("<8s4I", data)
    require(magic == b"ANDROID!" and size == 1584 and struct.unpack_from("<I", data, 40) == (4,)
            and struct.unpack_from("<I", data, 1580) == (0,)
            and ((name == "boot" and kernel > 0 and ramdisk == 0 and os_field == 0)
                 or (name == "init_boot" and kernel == 0 and ramdisk > 0 and os_field == OS_FIELD)),
            f"Unexpected {name} v4 header")


def reference(work, factory):
    stock = work / "reference"
    stock.mkdir()
    with factory.open("rb") as file:
        require(os.fstat(file.fileno()).st_size == archive.FACTORY_SIZE and
                archive.sha256_file(file) == archive.FACTORY_SHA256, "Factory archive identity mismatch")
        with zipfile.ZipFile(file) as outer, outer.open(archive.IMAGE_MEMBER) as inner, zipfile.ZipFile(inner) as images:
            metadata = images.read("android-info.txt").decode("ascii").splitlines()
            require("require board=akita" in metadata and
                    f"require version-bootloader={archive.BOOTLOADER}" in metadata, "Wrong factory board or release")
            for name in (*CHAIN, "vbmeta"):
                image = name + ".img"
                data = images.read(image)
                if name in CHAIN:
                    android_header(data, name)
                (stock / image).write_bytes(data)
            for name, size in SIZES.items():
                require(images.getinfo(name + ".img").file_size == size, "Factory sizes differ")
    root = info(work, stock / "vbmeta.img")
    avb_header(root)
    for name, location in CHAIN.items():
        image = stock / (name + ".img")
        avb(work, "verify_image", "--image", image)
        key_label = child(info(work, image), name)
        chain = descriptor(root, "Chain Partition", name)
        require(chain["Rollback Index Location"] == str(location) and chain["Flags"] == "0"
                and chain["Public key (sha1)"] == key_label, "Unexpected factory chain")
    for name in SIZES.keys() - CHAIN.keys():
        desc = descriptor(root, "Hash", name)
        require(desc["Hash Algorithm"] == "sha256" and desc["Flags"] == "0", "Unexpected factory hash")
    return root


def check_unsigned(work, source):
    require({p.name for p in source.iterdir()} == IMAGES | {"MANIFEST.json"}, "Unexpected unsigned package entries")
    for path in source.iterdir():
        private(path)
    doc = json.loads((source / "MANIFEST.json").read_bytes())
    require(doc["device"] == "akita" and doc["format"] == "akita-android-v4-package-v1"
            and doc["ram_only"] is False and doc["metadata"]["os_version"] == "17.0.0"
            and doc["metadata"]["os_patch_level"] == PATCH[:7], "Unexpected unsigned build metadata")
    for name, limit in SIZES.items():
        path = source / (name + ".img")
        require(64 <= path.stat().st_size <= limit, "Invalid source size")
        with path.open("rb") as stream:
            if name in CHAIN:
                android_header(stream.read(4096), name)
            stream.seek(-64, os.SEEK_END)
            require(stream.read(4) != b"AVBf", "Already signed source")
    run(work, sys.executable, "-I", "-B", BOOT / "compat/handoff.py", source)
    run(work, sys.executable, "-I", "-B", BOOT / "validate.py", source,
        "--unpack-bootimg", work / "unpack_bootimg.py")
    return doc


def sign(work, source, target):
    target.mkdir()
    keys = target / "keys"
    keys.mkdir()
    key = keys / "private.pem"
    run(work, "openssl", "genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:4096", "-out", key)
    private(key)
    run(work, "openssl", "pkey", "-in", key, "-pubout", "-out", keys / "public.pem")
    for name, limit in SIZES.items():
        image = target / (name + ".img")
        shutil.copyfile(source / image.name, image)
        if name in CHAIN:
            avb(work, "add_hash_footer", "--image", image, "--partition_name", name,
                "--partition_size", str(limit), "--algorithm", "SHA256_RSA4096", "--key", key,
                "--hash_algorithm", "sha256", "--salt", digest(image), "--rollback_index", str(INDEX),
                "--prop", f"com.android.build.{name}.os_version:17",
                "--prop", f"com.android.build.{name}.security_patch:{PATCH}")


def manifest(work, source, target, unsigned, root):
    images = {}
    pubkey = target / "keys/public.pem"
    for name, size in SIZES.items():
        path = target / (name + ".img")
        src = source / path.name
        private(path)
        expected = unsigned["images"][path.name]
        require(path.stat().st_size == (size if name in CHAIN else expected["size"]), "Candidate size mismatch")
        with path.open("rb") as stream:
            prefix = stream.read(expected["size"])
        require(hashlib.sha256(prefix).hexdigest() == expected["sha256"] == digest(src),
                f"Unsigned bytes changed for {name}")
        if name in CHAIN:
            key_label = child(info(work, path), name, source=src)
            avb(work, "verify_image", "--image", path, "--key", pubkey)
            require(key_label != descriptor(root, "Chain Partition", name)["Public key (sha1)"],
                    "Expected an independent owner key")
        else:
            desc = descriptor(root, "Hash", name)
            require(desc["Image Size"] != f"{len(prefix)} bytes" or
                    hashlib.sha256(bytes.fromhex(desc["Salt"]) + prefix).hexdigest() != desc["Digest"],
                    "Expected custom payload, found a matching stock hash")
        images[path.name] = {"size": path.stat().st_size, "sha256": digest(path),
                             "source_sha256": expected["sha256"], "avb_footer": name in CHAIN}
    return {
        "format": "akita-owner-candidate-v1", "device": "akita", "slot": "b",
        "reference": archive.BUILD, "factory_sha256": archive.FACTORY_SHA256,
        "algorithm": "SHA256_RSA4096", "rollback_index": INDEX, "security_patch": PATCH, "os_version": "17",
        "stock_chain_locations": CHAIN, "stock_vbmeta_matches": False, "bootloader_acceptance": "untested",
        "owner_public_pem_sha256": digest(pubkey), "images": images,
    }


def check_candidate(work, source, target, unsigned, root, *, create):
    private(target, directory=True)
    keys = target / "keys"
    private(keys, directory=True)
    require({p.name for p in keys.iterdir()} == {"private.pem", "public.pem"}, "Unexpected key directory entries")
    private(keys / "private.pem")
    private(keys / "public.pem")
    doc = manifest(work, source, target, unsigned, root)
    records = "".join(f"{entry['sha256']}  {name}\n" for name, entry in sorted(doc["images"].items()))
    index, signature, sums = (target / n for n in ("MANIFEST.json", "MANIFEST.sig", "SHA256SUMS"))
    encoded = (json.dumps(doc, indent=2, sort_keys=True) + "\n").encode()
    if create:
        index.write_bytes(encoded)
        sums.write_text(records, encoding="ascii")
        run(work, "openssl", "dgst", "-sha256", "-sign", keys / "private.pem", "-out", signature, index)
    for path in (index, signature, sums):
        private(path)
    require({p.name for p in target.iterdir()} == IMAGES | {"keys", index.name, signature.name, sums.name},
            "Unexpected output entries")
    run(work, "openssl", "dgst", "-sha256", "-verify", keys / "public.pem", "-signature", signature, index)
    require(index.read_bytes() == encoded and sums.read_bytes() == records.encode(), "Digest manifest differs")


def prepare(source, factory, tools, *, create):
    source = source.absolute()
    private(source, directory=True)
    private(source.parent, directory=True)
    require(source.name == "unsigned" and BOOT.parent not in source.resolve().parents,
            "Use a private unsigned directory outside the repository")
    target = source.parent / "owner"
    if create:
        require(not os.path.lexists(target), "Output already exists")
    with tempfile.TemporaryDirectory(prefix=".owner-", dir=source.parent) as tmp:
        work = Path(tmp).resolve()
        for name, checksum in TOOLS.items():
            script = work / Path(name).name
            shutil.copyfile(tools / name, script)
            require(digest(script) == checksum, "AOSP tool checksum mismatch")
        root = reference(work, factory)
        unsigned = check_unsigned(work, source)
        candidate = work / "owner" if create else target
        if create:
            sign(work, source, candidate)
        check_candidate(work, source, candidate, unsigned, root, create=create)
        if create:
            require(not os.path.lexists(target), "Output appeared during signing")
            candidate.rename(target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["create", "verify"])
    parser.add_argument("--unsigned", type=Path, required=True)
    parser.add_argument("--factory", type=Path, required=True)
    parser.add_argument("--tools", type=Path, required=True)
    args = parser.parse_args()
    os.umask(0o077)
    try:
        prepare(args.unsigned, args.factory, args.tools, create=args.action == "create")
    except Rejected as exc:
        print(f"Rejected. {exc}", file=sys.stderr)
        return 1
    except (OSError, KeyError, TypeError, ValueError, struct.error, zipfile.BadZipFile):
        print("Rejected. Missing, malformed or unreadable input.", file=sys.stderr)
        return 1
    print("Akita B candidate verified offline. Two owner AVB signatures and five manifest hashes checked.")
    print("Stock vbmeta does not match. Hardware acceptance is untested. Keep the entire directory private.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
