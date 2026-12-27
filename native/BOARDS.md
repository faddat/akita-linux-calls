# Three Pixel kernels in the Manjaro lab

The Pixel 8a, 8 Pro and 9 Pro XL use distinct board descriptions. A kernel
can run on QEMU's virtual hardware without its own board description ever
being used for a boot. The table covers the virtual tests. See the separate
[physical Akita run](../docs/AKITA-HARDWARE.md). None of these packages
is a phone installer.

| Model | Kernel recipe | Separate package checker | Tested in QEMU |
| --- | --- | --- | --- |
| Pixel 8a (Akita) | [RAM lab](README.md), [display study](../display/) | [Android v4](../boot/) | Extracted boot, streamed root, Phosh, Iroh with Komodo |
| Pixel 8 Pro (Husky) | [RAM lab](../husky/kernel/) | [Android v4](../husky/boot/) | Extracted boot with August and December references, Iroh with Komodo stage 1 |
| Pixel 9 Pro XL (Komodo) | [RAM lab](../komodo/kernel/), [stage 1](../komodo/peripherals/) | [Android v4](../komodo/boot/) | Extracted boot on both profiles, Iroh with Akita or Husky |

The mixed pairs passed outgoing and return calls with two distinct synthetic
voices, decline, mute, unmute and an echo across both guests. The Husky and
Komodo stage 1 pair scored 0.986 to 0.991 in the four one-way STOI speech
measurements and 0.971 on the two-hop echo. The link had no internet route.
QEMU provided virtual Ethernet, display and input. Audio used ALSA loopback.

## Build a private lab

Use the [builder setup](README.md#build-once-in-an-arm64-linux-vm) on
disposable ARM64 Linux and prepare a single trusted Manjaro ARM root. Set
`MANJARO` to its absolute directory. For Akita, use the main recipe.
For each other profile, run one of the following from the repository root.
Use new paths outside the checkout and keep each parent private.

```sh
umask 077
BUILD="$HOME/husky-kernel"
LAB="$HOME/husky-private"
JOBS=4 husky/kernel/build.sh "$BUILD"
python3 husky/kernel/check.py --build "$BUILD"
JOBS=3 native/assemble-ram.sh husky "$MANJARO" "$BUILD" "$LAB"
python3 native/board.py --device husky "$LAB/board"
```

```sh
umask 077
BUILD="$HOME/komodo-kernel"
LAB="$HOME/komodo-private"
JOBS=4 komodo/kernel/build.sh "$BUILD"
python3 komodo/kernel/check.py --build "$BUILD"
JOBS=3 native/assemble-ram.sh komodo "$MANJARO" "$BUILD" "$LAB"
python3 native/board.py --device komodo "$LAB/board"
```

For [Komodo stage 1](../komodo/peripherals/) use distinct paths and its
own build and check commands before assembling with `--device komodo`
on the checker. Retain the raw selector from the same kernel build. The
baseline and stage 1 release strings and vendor header arguments differ.

- `$LAB/lab` is the virtual pair. Two builds can be paired with
  [pair.py](pair.py) for [direct Iroh calls](../iroh/).
- `$LAB/board` holds the device tree, kernel, root, loader and separate
  SSH identity for the [USB receiver](USB.md). Only the Image and root
  may be hard-linked to the matching files in the sibling lab directory.
- The checker requires matching kernel and loader releases, exactly one
  model marker, the expected two compatible strings in order, private
  file permissions, matching keys and the correct root size and hash.
  It detects mix-ups. It cannot authenticate the original source.
- Use the model's package instructions in the table and the
  [no-console handoff test](HANDOFF.md). That test extracts the compressed
  kernel and ramdisks and streams the matching read-only root into RAM.

Keep all generated files local, including the boot images. The loader
contains a private SSH host key. A build label sets the month in a lab
header and establishes no rollback or recovery state. Disabling Linux UFS
does not prevent earlier bootloader writes. Display, touch, charging, USB,
audio hardware, Wi-Fi, cellular data and carrier voice need independent
verification on each model.
