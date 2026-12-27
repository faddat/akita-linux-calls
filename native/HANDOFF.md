# Boot the packaged kernel and ramdisks with no initial console

Use a trusted private [board bundle](README.md) and its matching
[unsigned Android-v4 package](../boot/README.md). Keep both directories and
their parents private and unchanged throughout the test. Run from the repository
root with Python 3.10+, OpenSSH, `lz4`, `dtc`, `fdtget` and
`qemu-system-aarch64` with user networking. Allow 4 GiB of guest RAM.

```sh
python3 native/test-handoff.py /path/to/board /path/to/unsigned \
    --unpack-bootimg /path/to/aosp-tools/system/tools/mkbootimg/unpack_bootimg.py
```

Apple Silicon defaults to HVF. Linux arm64 with `/dev/kvm` defaults to KVM.
Other hosts default to TCG. Override with `--accel hvf`, `--accel kvm` or
`--accel tcg`. Slow emulation can exceed the receiver's 300-second upload limit.

The runner checks the board, the [static handoff](../boot/compat/README.md),
the package and the AOSP unpacker hash in `boot/toolchain.lock.json`.
It decompresses the kernel from `boot.img` and compares it, the Akita DTB and
the main initramfs byte for byte with the board. It concatenates the extracted
ramdisks in order, without page padding or recompression.

1. `vendor_boot.img` supplies an empty legacy LZ4 archive.
2. `vendor_kernel_boot.img` supplies the private initramfs.
3. `init_boot.img` supplies the final empty legacy LZ4 archive.

One diskless VM runs with `console=null`. SSH uses only the board client key and
pinned host identity. Restricted networking forwards `127.0.0.1:26371` to the
early receiver on 2222 and `127.0.0.1:26372` to the system service on 2223.
The second NIC attaches to an empty virtual hub. The receiver must reject an
unrelated command and an empty upload before verifying the streamed
`root.sqfs`. The second SSH check requires Manjaro ARM, systemd as PID 1,
the expected kernel, a SquashFS-backed overlay, no default routes and an active
access service. The test requires the kernel's unavailable-initial-console
warning, an empty console list, silent serial output and a freed initrd
without unpack errors. A kernel with a functioning null console may fail this
specific regression test.

Temporary private directories are removed on exit and the VM is stopped.
The validators create their own temporary directories beside the inputs.
The VM uses QEMU's `virt` device tree and explicit lab arguments. It cannot
establish Pixel bootloader behavior, AVB acceptance, real RAM layout, USB
enumeration or hardware operation. No phone or USB passthrough is involved.

Run the offline fixtures with
`python3 -m unittest discover -s native/tests -p test_handoff.py`.
