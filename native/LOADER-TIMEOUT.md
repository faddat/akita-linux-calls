# Optional Akita USB loader deadline

**Off by default.** The regular loader keeps waiting for a verified root.
The optional [helper](akita-loader-timeout.c) gives a Pixel 8a RAM loader
600 seconds from arming to receive the complete, authenticated root. If
the deadline expires, it requests bootloader mode once. It cannot guarantee
that Linux will restart or that the bootloader will honor the request.
Keep the [recovery constraints](../recovery/) and [thermal limits](../power/)
in view. A [physical 8a](../docs/AKITA-HARDWARE.md) recorded arming and
disarming on two verified roots. Expiry on hardware remains untested.

## Build offline

On the [ARM64 Linux builder](README.md#build-once-in-an-arm64-linux-vm),
use the complete Akita Kbuild directory and a new private output path.
The option is a build environment variable, unavailable to USB clients or
kernel command-line arguments. The loader does not parse a configurable
timeout at runtime.

```sh
release="$BUILD/kernel-out/include/config/kernel.release"
AKITA_LOADER_TIMEOUT=600 native/check-loader-timeout.sh "$release"
AKITA_LOADER_TIMEOUT=600 native/build-initramfs.sh \
  "$ROOT_SQFS" "$release" "$NEW_PRIVATE_DIR" "$CLIENT_PUB"
```

The build creates a fresh SSH host identity. Keep it with its own archive
and private manifest. For a complete matching set, prefix the existing
[private board assembly](README.md#private-board-inputs) command with
`AKITA_LOADER_TIMEOUT=600` and choose a fresh destination. A virtual guest
built in that invocation carries the binary but never starts it.

[The preflight](check-loader-timeout.sh) accepts the pinned Akita lab2
03014b76 releases (base, display330 and display330-tmu). It checks the
kernel configuration, disabled UFS host, board DTB, warm restart argument
and PMU reboot-mode node. Other boards, unsupported releases and any
value except exactly `600` fail the opted-in build. Unset the variable for
the ordinary build, which skips these checks and omits the binary.

## Runtime behavior

[PID 1](init) completes its storage, kernel and board checks before starting
the helper for Akita, ahead of USB gadget setup and the controller wait.
The timer uses absolute Linux `CLOCK_BOOTTIME` ticks. Starting or retrying
an upload does not extend the deadline. It keeps running through USB setup
errors and receiver exits. The [receiver](receive) creates the ready marker
only after verifying the byte length and SHA-256 of the allowed root. That
marker disarms the helper. PID 1 waits for the child to exit before moving
the mounts or executing `switch_root`. There is no deadline after that point.

The helper requires the matching release, a BusyBox PID 1 parent, the exact
`google,zuma-akita` and `google,zuma` compatible list, one `reboot=warm`
argument and a live `warm` kernel mode. It verifies the [Zuma PMU device tree](https://github.com/omamobile/linux-omamobile/blob/03014b76eb5179e5058bca601d03c3125556d1b6/arch/arm64/boot/dts/exynos/google/zuma.dtsi#L1321-L1339),
including the bootloader selector `0xfc` and offset `0x810`. It requires a
[bound syscon driver](https://github.com/omamobile/linux-omamobile/blob/03014b76eb5179e5058bca601d03c3125556d1b6/drivers/power/reset/syscon-reboot-mode.c#L39-L82)
for that same device-tree node and the exact token `bootloader` in the
[kernel's registered modes](https://github.com/omamobile/linux-omamobile/blob/03014b76eb5179e5058bca601d03c3125556d1b6/drivers/power/reset/reboot-mode.c#L42-L73).

On expiry the helper rechecks the live board, command line, warm mode,
syscon binding and registered modes, then checks the ready marker again.
Its only request is [Linux RESTART2](https://man7.org/linux/man-pages/man2/reboot.2.html)
with argument `bootloader`. Userspace never accesses PMU registers or writes
slot metadata. There is no generic restart, retry or fallback slot change.
Missing runtime support, a helper failure or a returned request leaves the
original USB path usable if it was working. If USB failed, the original
stop or wait loop can then last indefinitely. This userspace timer cannot
cover a failure before it starts, a kernel hang or a failed hardware reset.

## Inspect a running lab

After a successful handoff an authenticated root session can read the
volatile history with `cat /run/akita/loader-timeout`. The early receiver
remains restricted to the root upload. No additional SSH command is enabled.

| History | Interpretation |
| --- | --- |
| `armed 600`, then `disarmed verified-root` | The helper armed and saw the receiver's success marker. |
| `unarmed warm-reboot` | The warm argument or live kernel mode failed validation. |
| `unarmed board`, `unarmed device-tree` or `unarmed syscon-driver` | A board, PMU or registered-mode check failed at startup or expiry. |
| `unarmed clock` or `disarmed clock-error` | The helper could not use the timer. |
| `request-returned` | The request returned to userspace. No retry followed. |
| Missing or incomplete record | No evidence that the timer completed. |

The record disappears on reset. A failed USB connection alone cannot show
whether the guard armed. Running the following offline tests uses fake
time, synthetic sysfs and device trees, and a fake request function. The
test binary excludes the production reboot API.

```sh
python3 -B -m unittest discover -s native/tests -p test_loader_timeout.py -v
```

A Linux ARM64 builder successfully compiled this helper into a private
display330-tmu initramfs. The extracted image reached Manjaro in QEMU with
no initial console. The virtual boot bypasses the Akita timer. The expiry
logic has only been exercised in fixtures.
