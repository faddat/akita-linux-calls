# Manjaro ARM rootfs provisioning

`provision-manjaro-arm.sh` uses the Manjaro ARM package repositories through
pacman and keeps pacman's required package signature checks enabled. It does
not fetch individual package files or replace repository keys. Run on a native
aarch64 Manjaro ARM install:

```sh
sudo ./provision-manjaro-arm.sh base
sudo ./provision-manjaro-arm.sh ui
```

The UI stage is optional and separate because Phosh brings a large GNOME and
Wayland dependency set. `all` installs both stages in one transaction.
Choose `apps` to install both stages plus 29 additional packages for an offline
lab, including GNOME applications, mobile settings, fonts and media support.
The [provisioner](provision-manjaro-arm.sh) lists every package in
`app_packages`. All three groups share a single `pacman -Syu` transaction.

For a fresh, private Linux guest rootfs build, use the outer entrypoint:

```sh
sudo ./rebuild-manjaro-arm-rootfs.sh /absolute/new/rootfs \
  --archive /path/to/Manjaro-ARM-aarch64-20261102.tar.gz \
  --cache-dir /path/to/read-only/pacman-cache \
  --stage all --mirror mirrorservice
```

For the [expanded app image](../native/apps/), replace `--stage all` with
`--stage apps` and stage the desktop with `AKITA_DESKTOP=apps`. The rebuild
still contacts the selected mirror. Check the resulting `.packages.txt` for
installed versions. Application presence alone cannot establish camera,
audio, cellular or network functionality.

Omit `--archive` to fetch the official 2026-11-02 GitHub release asset. The
entrypoint checks its pinned SHA-256 before extraction, refuses an existing
destination, preserves archive ownership and metadata, and runs the inner
provisioner in a private mount namespace. The selected mirror must be one of
the official ARM-stable mirrors recorded in the rootfs image. Temporary
`/proc`, `/dev`, `/sys`, and optional read-only package-cache mounts are torn
down by a trap on both success and failure. It only builds `NEWDIR`; it does
not flash or deploy anything. On success it writes private sidecars beside
`NEWDIR`: `.manifest.txt` for source/mirror/signature facts, `.packages.txt`
for the installed package set, and `.repo-snapshot.txt` for selected package
versions, build dates, and signer metadata.

The entrypoint completed an all-stage rebuild in the private aarch64 guest
using the official GitHub fetch and the existing package cache mounted
read-only. The archive hash matched, all requested packages installed, and
the build emitted private package and repository manifests. No deployment was
performed.

## Verified package set

The 2026-11-02 official Manjaro ARM rootfs was copied to a private aarch64
Linux guest and updated with `pacman -Syu`. After initializing and populating
the documented `archlinuxarm`, `manjaro`, and `manjaro-arm` keyrings, pacman
checked package signatures and installed the following ARM packages:

- Networking: NetworkManager 1.46.0-2, wpa_supplicant 2:2.10-8, iproute2
  6.7.0-1, and linux-firmware 20240220.97b693d2-1.
- Audio and SIP: alsa-lib and alsa-utils 1.2.11-1, Baresip 3.9.0-1, Opus
  1.4-1, and libsndfile 1.2.2-2.
- Base tools: systemd 255.3-1, dbus 1.14.10-2, Python 3.11.7-1, and OpenSSH
  9.6p1-3; iputils 20240117-1 and sed 4.9-3.
- Build tools: binutils 2.38-5.1, gzip 1.13-2, make 4.4.1-2, fakeroot
  1.33-2, and zstd 1.5.5-1. These are installed through pacman with trusted
  package signatures and let the pure shell/Python packages use makepkg's
  strip, gzip, and zstd packaging steps.
- Optional mobile UI: Phosh and Phoc 0.37.0-0.1, Squeekboard 1.24.0-1, GTK3
  1:3.24.41-1, Python-GObject 3.46.0-1, seatd 0.8.0-1, and PipeWire.

The Baresip package contains `account`, `menu`, `uuid`, `stdio`, `g711`,
`aufile`, `sndfile`, `alsa`, and `opus` modules. Package file checks reported
no missing files, and `ldd` found no missing libraries for those modules.

## Repository age and hardware limits

The rootfs pacman configuration sets `SigLevel = Required DatabaseOptional`.
That requires trusted signatures on package archives. It does not require a
signature on each sync database; if a `.db.sig` is supplied, pacman verifies
it, and if it is absent, pacman accepts the database. The build scripts
preserve that official setting and do not use `TrustAll`, `SigLevel Optional`,
or another signature bypass. The rootfs archive itself is checked against the
pinned SHA-256 in `SHA256SUMS`; this is an integrity pin, not a separate
GitHub publisher signature.

At verification time the official ARM-stable mirrors were reachable, with
stable `core` metadata dated 2024-07-21 and `extra` dated 2025-09-24. The
official BoxIt state file also reports its last branch change as
2025-09-24T17:38:01Z; community and mobile databases are dated 2024-03-20 and
are effectively empty. The matching package metadata lists older builds:
pacman 6.0.2 (2022), glibc 2.35 (2022), binutils 2.38 (2022), gzip 1.13
(2023), iputils 20240117 (2024), NetworkManager 1.46 (2024), linux-firmware
20240220 (2024), Baresip 3.9 (2024), and Phosh 0.37 (2024). This does not
prove a specific vulnerability, but it does not establish timely security
maintenance either. The rebuild entrypoint emits a private package manifest
and repo metadata snapshot to support later review.

The [Pixel 8a hardware report](../docs/AKITA-HARDWARE.md) records Phosh
display output and a Wi-Fi interface that remained software blocked.
Built-in audio routing and cellular calls remain unverified. The raw rootfs
lacks a regular user account, so a desktop post-install hook may warn about
UID 1000. [`native/stage-root.sh`](../native/stage-root.sh) creates the
runtime user, prepares the locale and masks automatic network management
for the RAM lab.
