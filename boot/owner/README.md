# Offline owner signing for Akita

**The candidate fails the stock AVB chain.** Google's unchanged `vbmeta`
expects the factory signing key for `boot` and `init_boot`, and the original
hashes for `vendor_boot`, `vendor_kernel_boot` and `dtbo`. This tool only
establishes owner authentication and local file integrity. It cannot
establish bootloader acceptance, a working fallback or a safe hardware
rollback state. There is no installation operation.

The target is an already unlocked Pixel 8a development device. Slot B is a
restriction in the candidate manifest. AVB uses the ordinary unsuffixed
partition names, so image bytes alone cannot enforce this restriction. An
existing Android installation in B would conflict with this layout.

## Run locally

Use Python 3.10+, OpenSSL, `lz4`, `dtc`, `fdtget` and the [pinned AOSP
tools](../toolchain.lock.json) already present locally. Use your own
unmodified Akita CP4A.261205.008.B2 outer factory ZIP. The tool makes no
network requests. The [unsigned output](../README.md) must be named
`unsigned` in a private directory outside the repository. Its parent and
all files must be owner-only. The new sibling `owner` must be absent for
creation. Run from the repository root.

```sh
python3 -I -B boot/owner/prepare.py create \
  --unsigned /private/build/unsigned \
  --factory /private/reference/akita.zip \
  --tools /private/aosp-tools

python3 -I -B boot/owner/prepare.py verify \
  --unsigned /private/build/unsigned \
  --factory /private/reference/akita.zip \
  --tools /private/aosp-tools
```

The checker pins the [factory ZIP identity](../../recovery/check_archive.py)
and checks the board, software release, actual stock v4 headers, child
signatures, rollback data and parent descriptors. It runs the five-image
validator and [handoff checks](../compat/) before signing. Keep the
`unsigned` directory for subsequent comparisons.

The new private directory contains five images, `SHA256SUMS`, a canonical
`MANIFEST.json`, a detached RSA/SHA-256 `MANIFEST.sig` and a `keys`
directory. **Keep this directory private.** The generated RSA-4096 private
key is unencrypted, with file mode 0600 in a 0700 directory. The Linux
ramdisk can also contain credentials. Never distribute this directory or
publish these images. The verifier uses the local public key and checks
permissions on both key files. An adjacent public key alone is no independent
proof of identity if an attacker can replace the entire directory.

## Reference and differences

| Property | Akita CP4A.261205.008.B2 and candidate |
| --- | --- |
| Boot headers | v4. Only `init_boot` carries 17.0.0 and 2026-12. |
| Child sizes after AVB padding | `boot` 67,108,864 bytes and `init_boot` 8,388,608 bytes |
| Footer and hash descriptor | AVB 1.0, SHA256_RSA4096, SHA-256, flags 0 |
| Child metadata | Rollback index 1796428800, location 0, OS 17, patch 2026-12-05 |
| Parent chain | The stock parent assigns locations 2 and 4. No parent image is created or changed. |

The [Omamobile Akita first boot](https://github.com/omamobile/omamobile/blob/a82ee83a248784fe6cb8bd1c4b726eae1473d6e9/device/akita/BRINGUP-M1.md#L118-L137)
used an earlier Android release. We follow the [footer recipe](https://github.com/omamobile/omamobile/blob/a82ee83a248784fe6cb8bd1c4b726eae1473d6e9/bin/omamobile#L1217-L1243)
with the December archive's values and a fresh owner key. Each salt is the
SHA-256 of the unsigned image. Only the stock reference carries Google's
release fingerprint. The OS and patch fields are reference metadata and
make no claim about Manjaro's patch status.

Only the two boot images receive AVB footers. The other three are
byte-for-byte copies authenticated locally by the detached manifest. The
manifest signature is for offline verification only. No stock firmware,
bootloader settings, verification flags or device rollback counters are
modified.

## Tests

```sh
python3 -B -m unittest discover -s boot/owner -v
AKITA_AVB_TOOLS=/private/aosp-tools python3 -B -m unittest discover -s boot/owner -v
```

The optional second run adds real signing with a disposable key and
synthetic image bytes. It checks rejection of a modified manifest and a
modified signed payload. Neither run needs factory files or a phone.
