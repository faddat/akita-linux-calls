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
Python's standard library. It hashes the selected file, inspects ZIP member
names and small build metadata, and checks member CRCs. It never extracts or
executes archive members and does not access the network, adb, or fastboot.
The full CRC pass can take a while on multi-gigabyte archives.

```sh
python3 check_archive.py /path/to/local-archive.zip
```

The checker recognizes a full OTA by its payload and metadata members, or a
factory package by its nested Akita image ZIP, bootloader/radio images, scripts,
and required partition images. It checks build metadata for `akita`,
`CP4A.261205.008.B2`, and bootloader `akita-17.0-16433839`. It does not run
factory scripts. The expected byte sizes currently encoded are 3,154,927,291
for the full OTA and 3,987,945,099 for the factory package; the factory size
was also observed on the local archive checked for this task.

The checker compares the local SHA-256 with Google's published Akita checksums
for this build: full OTA
`a909b0144e0b771b14c8c1a37ab070a64d0569ec6bc1bc2dd6802901f6182830` and
factory image
`004e5f3a726f6f34bda82af28253b55c1ef608423e38d50d556df3731fe0d9da`.
These rows were verified on Google's [full OTA listing](https://developers.google.cn/android/ota?hl=en)
and [factory image listing](https://developers.google.cn/android/images?hl=en)
on 2026-12-27. The checker verifies archive bytes against those digests; it
does not separately validate Google's OTA signing key.

Google says full OTA packages can restore/update a Pixel without unlocking or
wiping, while installing a factory image erases device data and Google
recommends the full OTA as the easier and safer option in most cases. This
archive check performs neither operation and is not evidence that either slot
is bootable, that AVB/rollback checks will pass, or that Android fallback is
ready. See [Google's full OTA listing](https://developers.google.com/android/ota)
and [factory image listing](https://developers.google.com/android/images).
