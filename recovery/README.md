# Android preflight for akita MP1.0

This is an observational preflight for one supported target profile: Pixel 8a
(`akita`), hardware revision `MP1.0`, Android build
`CP4A.261205.008.B2`, bootloader `akita-17.0-16433839`, and DTBO index 18.
Any missing or different profile value is blocked as unsupported or drifted.

The default workflow is fixture-only. It does not look for or invoke adb unless
both explicit live-read flags are supplied.

The [offline Fastboot check](SLOTS.md) covers the current slot, both
bootability flags and the target partition capacities. A slot marked
unbootable cannot serve as the fallback even when its success bit is set.

## Rehearse a compact package offline

Run this on a trusted Mac or Linux host with Python 3.11+, QEMU and the
[compact signing and handoff tools](../native/compact/#check-the-locally-signed-package-on-a-virtual-board).
It needs the matching **factory and full OTA** archives for the build
above. Keep both ZIPs intact. Use a private, quiescent Akita build
directory with `boot/`, `unsigned/`, `owner/` and `SHA256SUMS`.

Use absolute local paths. Set `BUNDLE_SHA256` to the digest of
`$out/SHA256SUMS` and `MANIFEST_SHA256` to the digest of
`$out/owner/MANIFEST.json` recorded independently when building and
signing. Computing these from an untrusted download would accept a
replacement key or a different image. From the repository root run

```sh
python3 -IB recovery/rehearse.py "$out" \
  --factory "$FACTORY" --ota "$FULL_OTA" --tools "$AOSP_TOOLS" \
  --bundle-sha256 "$BUNDLE_SHA256" --manifest-sha256 "$MANIFEST_SHA256"
```

`AOSP_TOOLS` is the parent of the pinned `system` directory. The check
verifies the two stock archives, the signed owner's package and the
expected refusal to start the Pixel keypad on a diskless QEMU board.
It then copies the five images into a temporary directory, checking
their names, capacities and SHA-256 digests. For each private copy, it
removes the final byte and separately changes that byte. Both faults
must be detected. It restores and rechecks the copy before moving to
the next one and discards the temporary directory on exit.

This tests **host files only**. There are no ADB or Fastboot commands,
slot changes or writes to any phone. It cannot check what is on the
device, predict whether it will boot or prove a way back to Android.
Keep [slot observations](SLOTS.md) and [boot history](../docs/AKITA-SLOT-LIFECYCLE.md)
separate from the rehearsal.

## Fixture tests

From this directory:

```sh
python3 -m unittest discover -s tests -v
```

The two JSON fixtures are synthetic examples, not captures from a phone. They
demonstrate the format for Android observations reporting slot A or slot B.
Single-record inspection is also offline:

```sh
python3 preflight.py --fixture tests/fixtures/akita-mp10-slot-a.json
```

## Explicit Android read

Only run this when Android is booted and the owner has deliberately chosen to
read these properties:

```sh
python3 preflight.py --live-read-only --confirm-android-properties-only --emit-json
```

The live path invokes only these commands, one property per command:

```text
adb -d shell getprop ro.product.device
adb -d shell getprop ro.boot.hardware.revision
adb -d shell getprop ro.build.id
adb -d shell getprop ro.boot.bootloader
adb -d shell getprop ro.boot.dtbo_idx
adb -d shell getprop ro.boot.verifiedbootstate
adb -d shell getprop ro.boot.flash.locked
adb -d shell getprop ro.build.version.security_patch
adb -d shell getprop ro.boot.slot_suffix
```

It does not enumerate devices or request a serial. It rejects missing and
unexpected values and prints no raw adb errors or unapproved properties. Its
slot line means only “this Android boot reported this slot.” It does not read
the other slot's contents or bootloader, slot-successful/unbootable flags,
rollback counters, or AVB descriptors.

To compare observations made after Android has independently booted from both
slots, save each JSON output locally and pass the two files:

```sh
python3 preflight.py --compare android-slot-a.json android-slot-b.json
```

The comparison checks that one matching observation says `_a`, one says `_b`,
and both match the fixed profile. It only reports matching observations. It
never claims fallback behavior is proven, AVB is safe, or installation is
ready. A successful result is not a substitute for Google OTA guidance or
project-specific recovery requirements.

## Sources

- [Google Pixel full OTA images](https://developers.google.com/android/ota) —
  Google identifies full OTA packages as a restore/update path that does not
  require unlocking or wiping; confirm the exact current akita package there.
- [Google Pixel factory images](https://developers.google.com/android/images)
  — build listings and Pixel 8 family anti-rollback/slot warning.
- [Google Pixel December 2026 update](https://support.google.com/pixelphone/thread/479958812/google-pixel-update-december-2026?hl=en-gb)
  — public build-family announcement for the December release.
- [Omamobile akita notes](https://github.com/omamobile/omamobile/blob/main/device/akita/NOTES.md)
  — upstream device observations for MP1.0 and the DTBO index. The repository
  records `akita-17.0-16433839` on a November 2026 stock build; this tool pins
  the December build profile supplied for this task and should be updated only
  when its intended firmware profile changes.
- [AOSP generic boot partition layout](https://source.android.com/docs/core/architecture/partitions/generic-boot)
  — Android boot image components and partition roles.

This tool does not install, flash, erase, switch slots, reboot, or modify
Android. It cannot certify a safe fallback or the compatibility of an
experimental kernel.

## Local stock archive check

`check_archive.py` checks one local Akita CP4A.261205.008.B2 ZIP using only
Python's standard library. It verifies the complete ZIP size and Google
SHA-256 before reading any member contents. It checks member names and CRCs
without extracting or executing files. No network, adb or fastboot is used.

```sh
python3 check_archive.py /path/to/local-archive.zip
```

| Akita archive | Bytes | Google SHA-256 reviewed on 2026-12-27 |
| --- | ---: | --- |
| [Full OTA](https://developers.google.cn/android/ota?hl=en#akita) | 3,154,927,291 | `a909b0144e0b771b14c8c1a37ab070a64d0569ec6bc1bc2dd6802901f6182830` |
| [Factory](https://developers.google.cn/android/images?hl=en#akita) | 3,987,945,099 | `004e5f3a726f6f34bda82af28253b55c1ef608423e38d50d556df3731fe0d9da` |

The full OTA check requires exact [Android metadata fields](https://android.googlesource.com/platform/build/+/refs/heads/main/tools/releasetools/ota_utils.py#322)
for `pre-device=akita`, `ota-type=AB`, the complete Android 17 release
fingerprint, build `CP4A.261205.008.B2`, incremental `16937301` and patch
level `2026-12-05`. Duplicate or malformed fields, an incremental source
build requirement, or any `ota-wipe`, `ota-downgrade` or `spl-downgrade`
field block the check.

The checker reads `payload.bin` once in chunks of at most 1 MiB. Its
[version 2 header](https://android.googlesource.com/platform/system/update_engine/+/refs/heads/main/update_metadata.proto#28)
defines where the manifest ends. The checker compares the exact byte counts
and Base64 SHA-256 values in [`payload_properties.txt`](https://android.googlesource.com/platform/system/update_engine/+/refs/heads/main/payload_generator/payload_properties.cc#85).
`METADATA_SIZE` and `METADATA_HASH` cover the header and manifest up to the
metadata signatures. `FILE_SIZE` and `FILE_HASH` cover the entire payload,
including signatures. The December full OTA passed these checks locally.
The checker confirms the certificate member exists and does not independently
validate signatures or signing keys.

For the factory package the checker inspects the nested Akita image ZIP,
bootloader and radio images, platform scripts, required partition names,
and board and bootloader requirements for `akita` and `akita-17.0-16433839`.
It never runs the scripts.

Google says full OTA packages can restore/update a Pixel without unlocking or
wiping, while installing a factory image erases device data and Google
recommends the full OTA as the easier and safer option in most cases. This
archive check performs neither operation and is not evidence that either slot
is bootable, that AVB/rollback checks will pass, or that Android fallback is
ready. See [Google's full OTA listing](https://developers.google.com/android/ota)
and [factory image listing](https://developers.google.com/android/images).
