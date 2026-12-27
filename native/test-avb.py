#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Round-trip our local lab package through AOSP's AVB library.

Only ephemeral files and a fresh test identity are used. No output images or
keys leave the temporary directory. This has no access to a device or its keys.
"""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

AVBTOOL = "1aa6f2b462aa67aa3fdf488bee83ab517de8ad9d8228c7b45c35267ab2cf6781"
BOUNDS = {"boot": 0x4000000, "init_boot": 0x800000, "vendor_boot": 0x4000000,
          "vendor_kernel_boot": 0x4000000, "dtbo": 0x1000000}
CHAIN = {"boot": 2, "init_boot": 4}
# Same index as the owner's CP4A.261205.008.B2 reference. Never set on hardware.
REFERENCE_INDEX = "1796428800"


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def validate_source(package, scratch):
    manifest = json.loads((package / "MANIFEST.json").read_text())
    if (manifest.get("device") != "akita" or manifest.get("ram_only") is not False or
            manifest.get("format") != "akita-android-v4-package-v1"):
        raise ValueError("Use the local laboratory packager's output")
    for name, size in BOUNDS.items():
        image = package / (name + ".img")
        entry = manifest["images"][image.name]
        if not image.is_file() or image.is_symlink() or not 0 < image.stat().st_size <= size:
            raise ValueError("Unexpected component")
        if digest(image) != entry["sha256"] or image.stat().st_size != entry["size"]:
            raise ValueError(f"Mismatched local package: {image.name}")
        with image.open("rb") as f:
            f.seek(-64, 2)
            if f.read(4) == b"AVBf":
                raise ValueError("Only unsigned copies of the lab's own components are accepted")
        shutil.copyfile(image, scratch / image.name)


def roundtrip(package, tool, work):
    def avb(*args):
        return subprocess.run([sys.executable, "-I", str(tool), *args], cwd=work, check=True,
                              stdout=subprocess.PIPE, text=True).stdout

    validate_source(package, work)
    subprocess.run(["openssl", "genpkey", "-algorithm", "RSA", "-pkeyopt",
                    "rsa_keygen_bits:4096", "-out", "private.pem"], cwd=work,
                   stderr=subprocess.PIPE, check=True)
    avb("extract_public_key", "--key", "private.pem", "--output", "public.avbpubkey")
    signer = ["--algorithm", "SHA256_RSA4096", "--key", "private.pem",
              "--rollback_index", REFERENCE_INDEX, "--prop", "akita.lab:offline-only"]
    root = ["make_vbmeta_image", "--output", "lab.img", *signer]
    verify = ["verify_image", "--image", "lab.img", "--key", "private.pem"]
    for name, limit in BOUNDS.items():
        image = f"{name}.img"
        args = ["add_hash_footer", "--image", image, "--partition_size", str(limit),
                "--partition_name", name, "--hash_algorithm", "sha256"]
        if name in CHAIN:
            avb(*args, *signer)
            if (work / image).stat().st_size != limit:
                raise ValueError(f"Unpadded {name}")
            avb("verify_image", "--image", image, "--key", "private.pem")
            descriptor = f"{name}:{CHAIN[name]}:public.avbpubkey"
            root.extend(["--chain_partition", descriptor])
            verify.extend(["--expected_chain_partition", descriptor])
        else:
            meta = f"{name}.descriptor"
            avb(*args, "--do_not_append_vbmeta_image", "--output_vbmeta_image", meta)
            root.extend(["--include_descriptors_from_image", meta])
    avb(*root)
    avb(*verify)
    avb(*verify, "--follow_chain_partitions")
    for name in (*CHAIN, "lab"):
        info = avb("info_image", "--image", name + ".img")
        fields = dict(line.split(":", 1) for line in info.splitlines()
                      if line.startswith(("Flags:", "Rollback Index:", "Algorithm:")))
        if (fields["Flags"].strip() != "0" or fields["Algorithm"].strip() != "SHA256_RSA4096"
                or fields["Rollback Index"].strip() != REFERENCE_INDEX):
            raise ValueError(f"Unexpected {name} integrity metadata")
    print("Verified both signed child images plus three hash descriptors against a fresh lab key.")
    print("Offline self-test only. No Google trust, bootloader acceptance or hardware safety established.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path)
    parser.add_argument("avbtool", type=Path, help="Pinned AOSP avbtool.py from boot/fetch-tools.py")
    args = parser.parse_args()
    tool = args.avbtool.resolve(strict=True)
    if digest(tool) != AVBTOOL:
        parser.error("Unexpected avbtool digest")
    with tempfile.TemporaryDirectory(prefix="akita-integrity-test-") as temporary:
        roundtrip(args.package.resolve(strict=True), tool, Path(temporary))


if __name__ == "__main__":
    main()
