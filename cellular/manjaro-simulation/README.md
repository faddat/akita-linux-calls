# SIM-free MMD and mmcli on Manjaro ARM

**Passed on the isolated aarch64 builder.** Manjaro's real `mmcli` 1.22.0
read the simulated LTE modem from Omamobile MMD. The unchanged
[`readiness.py`](../readiness.py) agreed on state, access technology and
signal quality. The simulator supplies the bearer and signal value. There
was no rmnet interface, route or live network. This checks the userspace
API and parser only. Akita boot, modem firmware, hardware, SIM registration,
IP traffic and calls remain untested by this fixture.

## What changed between clients

Both the [Debian 1.24.0 run](../simulation/README.md) and Manjaro 1.22.0
emitted `modem.generic.access-technologies.length` and
`modem.generic.access-technologies.value[1]`. Only the Debian run also
emitted `modem.3gpp.network-rejection-access-technology`. The probe reads
the indexed value and ignores the other two fields. No parser change was
needed. The Manjaro result was reproduced in fresh overlays.

| Observation | Manjaro ARM result |
| --- | --- |
| MMD, direct mmcli query and readiness probe | connected, LTE |
| mmcli and probe signal quality | 0 (simulated) |
| Probe pointed to a missing private socket while the real test bus stayed up | service/query unavailable |
| Synthetic sysfs and IPv4 route table | no rmnet device or default route |
| NetworkManager shim | query unavailable |

## Reproduce offline

Use a disposable aarch64 Linux builder with Bash, util-linux, GNU coreutils,
iproute2, GNU patch, GNU tar with xz, and noninteractive sudo. The kernel
must support mount, PID, IPC and network namespaces, procfs `subset=pid`,
tmpfs and overlayfs. Use trusted local inputs and keep the repository
outside the lower root. From this project's top directory run

```sh
./cellular/manjaro-simulation/run.sh \
    /path/to/manjaro-arm-root \
    /path/to/verified-package-cache \
    /path/to/omamobile
```

1. Use the unpacked [all-stage Manjaro ARM root](../../rootfs/README.md)
   with no live filesystems mounted inside. The tested rebuild used release
   `20261102`, Python 3.11.7-1, python-gobject 3.46.0-1, GLib 2.78.4-1,
   dbus 1.14.10-2 and libmm-glib 1.22.0-1.
2. Supply `modemmanager-1.22.0-1-aarch64.pkg.tar.xz` from a trusted,
   signature-checked Manjaro ARM package cache. The builder's cache was
   prepared separately by a download-only `pacman -Sw modemmanager`
   transaction. The runner rechecks the pinned SHA-256 and extracts only
   `usr/bin/mmcli`. It uses the lower root's existing libraries. No daemon,
   package install or extra client libraries were needed.
3. Supply the [pinned Omamobile tree](../OMAMOBILE-BUILD.md) at
   `a82ee83a248784fe6cb8bd1c4b726eae1473d6e9`. Only
   `packages/omamobile-modem-sit`, `packages/omamobile-mmd` and
   `tools/sit-sim` are copied. The runner applies [mmcli.patch](mmcli.patch)
   to a temporary copy of the [Debian harness](../simulation/test_mmd_readiness.py)
   for the Manjaro version and library path, isolation checks, signal assertion
   and missing-socket test.

## Isolation

The runner pins one CPU, creates private namespaces, checks that the only
link is loopback (down) and requires empty IPv4 and IPv6 route tables.
A fresh tmpfs-backed overlay keeps the root unchanged. The chroot has
private read-only procfs, empty read-only `/run` and `/sys`, and a private
`/dev` with just null, zero, random, urandom and a procfs fd link.
The fixture runs with UID/GID 65534 and no new privileges. The SIT daemon
uses `unix:ipc0`, a Unix router and boot mode `none`. MMD runs with
`--no-polkit` on its own private D-Bus. The probe sees synthetic sysfs and
procfs inputs and an `nmcli` shim that always fails. No system bus or
NetworkManager process participates. The runner discards the mounts,
sockets and logs at exit. The direct inner entry point refused to run
outside the namespace wrapper and no scratch directory remained after testing.
