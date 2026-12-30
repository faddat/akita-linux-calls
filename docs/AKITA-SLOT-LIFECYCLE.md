# Pixel 8a slot B trials

**Treat each Linux boot as a limited trial.** A review on 27 December 2026
found no documented Google interface for this standalone Manjaro build to
mark B successful. The [two hardware boots](AKITA-HARDWARE.md) demonstrate
Linux startup. On 30 December, stock Android reported a completed boot
on A. The transition to A was not observed and the remaining retry count
on B is unknown. The [RAM kernel](../native/ram.config)
omits UFS and the loader leaves slot metadata alone.

## What counts as success

[Android's bootloader rules][rules] distinguish three events.

| Event | Effect |
| --- | --- |
| Changing a slotted image or activating a slot | Clears its success flag and resets its trial count. Activation also clears the unbootable flag. |
| Attempting an unconfirmed slot | Costs an attempt even if Linux reaches the desktop. At the next selection with zero left, the bootloader marks that slot unbootable and looks for another successful, bootable slot. |
| Android confirms the running slot | Ends retry-based fallback for that installation. A zero retry count alone does not disqualify a successful slot. |

Selection and confirmation are separate. The [Fastboot client][fastboot]
offers slot selection. Android's userspace [fastbootd][fastbootd] can
acknowledge selection of the current slot without changing anything.
An acknowledgement cannot establish the remaining attempts.

The [Android Boot Control HAL][aidl] restricts `markBootSuccessful()` to
the currently booted slot. Android A therefore cannot confirm Linux B.
[Android bootctl][bootctl] uses that service. The [update verifier][verifier]
can defer confirmation to [vold's checkpoint commit][vold]. The public
[Zuma filesystem configuration][fstab] requests filesystem checkpoints.

The [Akita build][akita] inherits [Zuma's Pixel service][zuma].
Its public source [reads an Android slot property, defaulting to A][slot],
and [requests anti-rollback handling after confirmation][confirm].
[AVB guidance][avb] ties rollback-index advancement to successful slots.
The installed December firmware's exact behavior and hardware rollback
counters remain unverified. See also
[Google's May 2025 Pixel 8a fallback warning][google].

## How to bound the next trial

Omamobile's [Akita package][package] omits its boot-success marker. On
another Pixel 8a, [three boots exhausted B's attempts][loss]. Android A
started and reformatted shared `userdata`, erasing the Linux installation
there. Our RAM profile keeps Android's data partition out of Linux.

1. Keep the current session running for diagnostics where possible. Avoid
   automatic reboot loops, repeated slot activation and speculative retries.
2. Before a further B trial, require a fresh bootloader-mode observation
   of both slots, retries, selected slot and update status. Stop if A lacks
   a successful, bootable state, an update is pending, B is unbootable,
   or any state is unknown or unexpected. The [stock preflight][preflight]
   expects two successful slots and cannot certify a running B trial.
3. For unconfirmed B, reserve at least one attempt. Follow the [upstream
   two-attempt minimum][budget] before any step that could reset the phone.
   Reassess after each attempt. An unexpected restart can consume the reserve.
4. Keep the verified matching [stock recovery set][recovery] and user
   backups. Prioritize proving Android A still boots with intact data before
   extending the trial. Do not automate a success mark.

[rules]: https://source.android.com/docs/core/architecture/bootloader/updating
[fastboot]: https://android.googlesource.com/platform/system/core/+/a3b721a32242006b59cb12bd62c9133632af3a2d/fastboot/fastboot.cpp#578
[fastbootd]: https://android.googlesource.com/platform/system/core/+/a3b721a32242006b59cb12bd62c9133632af3a2d/fastboot/device/commands.cpp#346
[aidl]: https://android.googlesource.com/platform/hardware/interfaces/+/1a56e38edc2f2f6189ef405ee1edce554e15cbc0/boot/aidl/android/hardware/boot/IBootControl.aidl#93
[bootctl]: https://android.googlesource.com/platform/system/extras/+/fc2494a2abd7ab21774d03deb09c1362bbb0bba8/bootctl/bootctl.cpp#229
[verifier]: https://android.googlesource.com/platform/bootable/recovery/+/9565b5ee790a4ae7acd0c6c04a2b3e0c7eeced3c/update_verifier/update_verifier.cpp#370
[vold]: https://android.googlesource.com/platform/system/vold/+/5caf840c13bf9939fbfa3ae12e8d8523d349ca78/Checkpoint.cpp#182
[fstab]: https://android.googlesource.com/device/google/zuma/+/ed3585cd0d6b98a63034833ad7fac992b41e7bd9/conf/f2fs/fstab.zuma.f2fs#7
[akita]: https://android.googlesource.com/device/google/akita/+/a26432c9770f3399a9c8014fc0c95ad6650c8673/device-akita.mk#42
[zuma]: https://android.googlesource.com/device/google/zuma/+/ed3585cd0d6b98a63034833ad7fac992b41e7bd9/device.mk#45
[slot]: https://android.googlesource.com/device/google/gs-common/+/755a64eca6e84e1dbcf9bc5b79d4e5e20ec6d331/bootctrl/aidl/BootControl.cpp#318
[confirm]: https://android.googlesource.com/device/google/gs-common/+/755a64eca6e84e1dbcf9bc5b79d4e5e20ec6d331/bootctrl/aidl/BootControl.cpp#427
[avb]: https://android.googlesource.com/platform/external/avb/+/761178607206f4cb2af79ed9eec52d8cbd814adb/README.md#905
[google]: https://developers.google.com/android/images
[package]: https://github.com/omamobile/omamobile/blob/a82ee83a248784fe6cb8bd1c4b726eae1473d6e9/packages/omamobile-device-akita/README.md#L25
[loss]: https://github.com/omamobile/omamobile/blob/a82ee83a248784fe6cb8bd1c4b726eae1473d6e9/device/akita/HAPTICS-PLAN.md#L134
[budget]: https://github.com/omamobile/omamobile/blob/a82ee83a248784fe6cb8bd1c4b726eae1473d6e9/device/akita/BRINGUP-M5.md#L64
[preflight]: ../recovery/SLOTS.md
[recovery]: ../recovery/README.md
