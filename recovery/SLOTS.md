# Offline Akita slot inspection

[slots.py](slots.py) reads one saved JSON observation from the owner's
`Check-Pixel.command` collector. It does not contact a device, invoke
Fastboot or ADB, open images, or change any settings. Keep the capture
private and outside the repository.

```sh
python3 -B recovery/slots.py /private/path/status.json
python3 -B -m unittest discover -s recovery/tests -p test_slots.py
```

The input must be a regular UTF-8 JSON file up to 16 KiB with the collector's
22 distinct string fields. Missing, duplicate and unexpected keys are rejected.
An unavailable value blocks a metadata match. Diagnostics omit the file path,
unknown keys and raw values. The inspector cannot authenticate a saved record,
identify which phone produced it, or establish its age.

## Reading the result

| Exit | Meaning |
| --- | --- |
| 0 | The recorded fields match this lab profile. |
| 1 | One or more observations conflict with the profile or are unavailable. |
| 2 | The file is unreadable or its JSON structure is unsupported. |

**No result authorizes a write or a slot change.** This lab studies B as a
possible Linux target, so a current B is a conflict even if both slots
carry successful flags. A current A identifies the bootloader's selection.
It cannot demonstrate an Android boot from A. See the separate
[Android observation checks](README.md) for booted-slot evidence.

Android's [A/B partition selection guidance](https://source.android.com/docs/core/ota/ab)
makes a success marker meaningful only on a bootable slot. For example,
`slot-successful:a=yes` together with `slot-unbootable:a=yes` blocks the
observation. A cannot be counted as a fallback. The inspector requires
`slot-successful=yes` and `slot-unbootable=no` on **both** slots. It checks
each retry count as one decimal digit. Zero alone does not disqualify a
successful, bootable slot. The [AOSP bootloader decision process](https://source.android.com/docs/core/architecture/bootloader/updating)
applies exhausted retries to a slot without a success marker. These flags
cannot verify partition contents or predict actual recovery behavior.

## Local profile

These comparisons describe the lab's expectations for a saved observation.

- Product `akita`, hardware `MP1.0`, bootloader `akita-17.0-16433839`,
  `is-userspace=no`, `secure=yes`, `unlocked=yes`, two slots, current A.
- `snapshot-update-status=none` and `battery-soc-ok=yes`. The battery voltage
  must be a positive decimal integer of up to seven digits, optionally
  followed by a space and `mV` (for example, `4037 mV`). No charge
  threshold or remaining runtime is inferred from that number.
- Five hexadecimal B partition sizes must match the [packaging profile](../boot/validate.py).
  Boot, vendor boot and vendor kernel boot each use 64 MiB. Init boot uses
  8 MiB and DTBO uses 16 MiB. The collector supplies no A partition sizes.

The capture cannot verify an Android build, rollback counters, a particular
OTA's completion, AVB acceptance or fallback viability.
