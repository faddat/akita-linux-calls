# Optional package build test dependencies

These packages support upstream `makepkg` checks in a disposable Manjaro ARM
build root. They are separate from the default lab package set in
`provision-manjaro-arm.sh`.

- `diffutils` provides `cmp`, required by the `omamobile-gnss` `test/hosts.sh`
  check. It was installed from the official Manjaro ARM repository with
  pacman package signature checks enabled; the disposable root reported
  `diffutils 3.10-1` and `pacman -Qk` found no missing files.
- The GNSS PTY bridge check needs a private `/proc` and private `devpts`
  instance plus `/dev/fd` and `/dev/ptmx` links inside the chroot. Use no host
  `/dev` or `/sys` bind mounts. These are test runtime mounts, not packages.
- In the pinned GNSS checkout, those checks pass with this setup. Its normal
  `make -C bionic` path accepts public AOSP Bionic/Binder source and Android
  link libraries. The optional recipe
  [`build-gnss-bionic-open-source.sh`](build-gnss-bionic-open-source.sh) uses
  the AOSP Android 15 / API 35 release sources and AOSP `ndkstubgen` maps to
  make link-time `libc.so`, `libdl.so`, and `libbinder_ndk.so` stubs. The
  package's six GNSS artifacts then compile using the unchanged upstream
  Makefile and Debian Clang/LLD 19.1.7. The link stubs stay outside `prebuilt/`
  and are not installable runtime libraries; the output artifacts depend on
  Android's real system libraries at runtime, which this build does not test.
  This path needs neither the terms-gated NDK download nor extracted
  phone/vendor binaries. It does not skip or change the upstream checks.

## Full Manjaro package check

The pinned Omamobile checkout was `a82ee83a248784fe6cb8bd1c4b726eae1473d6e9`.
The public-source recipe was run twice with Debian Clang/LLD 19.1.7; all six
outputs had identical SHA-256 values. Those outputs were copied into a fresh
GNSS-only source copy in the private disposable Manjaro root, then the normal
`makepkg --noconfirm` ran with dependency checks enabled. It produced
`omamobile-gnss-0.2.14-1-aarch64.pkg.tar.zst`.
The package hash was
`4dca0fba82161ff7e4d6783c55516efec6c48aff4dfbc645184249a33975860f`. The
archive passed `zstd -t` and `pacman -Qp`; it contains the shim, GNSS client,
and both GNSS stub libraries. It was not installed.

The check output says `all checks passed`, with one explicit limit: the local
stock Akita vendor image does not contain the two config inputs needed for
vendor-specific `gps.xml` generation. No vendor binaries were used to build the
shim. No phone or radio was accessed, and no service was started; the
install-hook test uses a stand-in `systemctl`.

To repeat in a disposable Manjaro root that already has the signed package
dependencies installed, first create a new, unique staging directory. Do not
reuse an existing makepkg result directory:

```sh
root=/work/manjaro/rebuild-mobiledata
source=/work/manjaro/gnss-open-source-build/repro-source/reference/packages/omamobile-gnss
prebuilt=/work/manjaro/gnss-open-source-build/repro-run-4/prebuilt
check_name=gnss-open-source-check-$(date -u +%Y%m%dT%H%M%SZ)
stage=$root/home/builder/$check_name
test ! -e "$stage"
sudo install -d -o builder -g builder "$stage"
sudo cp -a "$source/." "$stage/"
sudo cp -a "$prebuilt" "$stage/bionic/prebuilt"
sudo chown -R builder:builder "$stage"
```

Run makepkg inside a private mount namespace with only proc and a private
devpts instance. The disposable root has synthetic `null`, `zero`, `random`,
and `urandom` nodes plus `/dev/fd` and `/dev/ptmx` symlinks; do not bind the
host's `/dev` or `/sys`:

```sh
sudo unshare --mount --propagation private /bin/bash -s "$check_name" <<'EOF'
set -euo pipefail
root=/work/manjaro/rebuild-mobiledata
check_name=$1
mount -t proc -o ro,hidepid=2,nosuid,nodev,noexec proc "$root/proc"
mount -t devpts -o newinstance,mode=0620,ptmxmode=0666,gid=5 devpts "$root/dev/pts"
cleanup() {
  umount "$root/dev/pts" 2>/dev/null || true
  umount "$root/proc" 2>/dev/null || true
}
trap cleanup EXIT
chroot --userspec=builder:builder "$root" /usr/bin/env \
  HOME=/home/builder USER=builder LOGNAME=builder \
  /usr/bin/bash -c "cd /home/builder/$check_name && /usr/bin/makepkg --noconfirm"
EOF
```

The resulting package stays in that new staging directory. No `pacman -U` or
service start is part of this check.

## Vendor XML configuration check

The optional `gps.xml` generation check remains untested. The test's
`gnss_config` path reads only `vendor/etc/gnss/gps.xml` and
`vendor/etc/gnss/lhd.conf` from an image root; it does not execute vendor
binaries. The matching local stock Akita factory archive was inspected offline
with 7-Zip. Its vendor image has four entries under `vendor/etc/gnss`, but
neither required config file is present. No proprietary file contents or
checksums were retained, and no substitute inputs were made. The normal check
therefore reports its explicit no-vendor-extract skip for this optional case.

The stock VINTF aggregate advertises `android.hardware.gnss` AIDL version 3
with `IGnss/default` and `IGnss/vendor` services. This is a family signal for
follow-up package selection, not evidence that the GNSS configuration inputs
or runtime are compatible. The public Akita device package has no GNSS profile
metadata. The GNSS package's `gnss-slsi.conf` profile declares Tegu, so it does
not establish the right profile for Akita.

Add further packages here only when an unmodified upstream check demonstrates
the dependency. Keep these additions out of the default lab package set unless
they are needed for normal phone operation.
