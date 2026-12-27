# Omamobile cellular userspace: offline validation

## Scope

The source is the official [Omamobile repository](https://github.com/omamobile/omamobile), checkout `a82ee83a248784fe6cb8bd1c4b726eae1473d6e9` (2026-12-27 snapshot). `git verify-commit` accepted its signature against the key published at [github.com/web-flow.gpg](https://github.com/web-flow.gpg): GitHub `<noreply@github.com>`, fingerprint `968479A1AFF927E37D1A566BB5690EEEBB952194`. No tag points directly to this commit, so the immutable commit hash is the reproducibility pin. The relevant Arch package definitions and tests are:

- [`packages/omamobile-modem-sit`](https://github.com/omamobile/omamobile/tree/a82ee83a248784fe6cb8bd1c4b726eae1473d6e9/packages/omamobile-modem-sit), version `0.3.58`, `arch=(aarch64)`.
- [`packages/omamobile-mmd`](https://github.com/omamobile/omamobile/tree/a82ee83a248784fe6cb8bd1c4b726eae1473d6e9/packages/omamobile-mmd), version `0.1.5`, `arch=(aarch64)`.
- [`tools/sit-sim`](https://github.com/omamobile/omamobile/blob/a82ee83a248784fe6cb8bd1c4b726eae1473d6e9/tools/sit-sim), the package's fake SIT modem.

The source snapshot was already present in the local project reference checkout. Only these package trees and the simulator were copied into `/work/cellular` on the isolated builder. No source fetch or package installation was performed.

## Reproduce the check

From the Omamobile checkout root on an ARM64 Linux builder with Python, PyGObject/GLib, D-Bus and systemd tooling already present:

```sh
mkdir -p /work/cellular/tmp
cd /work/cellular/packages/omamobile-modem-sit
TMPDIR=/work/cellular/tmp SIT_SIM=/work/cellular/tools/sit-sim ./test/all

cd /work/cellular/packages/omamobile-mmd
TMPDIR=/work/cellular/tmp SIT_SIM=/work/cellular/tools/sit-sim ./test/all
```

The test scripts parse every shipped Python/shell file, run unit tests, stage
the package's `install` payload in a temporary directory, and validate staged
launchers and systemd units. SIT tests also exercise the fake modem protocol;
MMD tests start their own private D-Bus bus and fake SIT daemon, then run the
SIT simulator chain. They do not use the machine's system bus or any modem
device.

## Result on the isolated builder

Builder: Debian GNU/Linux 13 (trixie), `aarch64`, Python 3.13.5, PyGObject
3.50.0, D-Bus and `systemd-analyze` present. No `apt` command was run.

SIT `0.3.58` passed:

- shell and Python source syntax checks;
- unit tests plus the RIL against `tools/sit-sim`;
- the suspend hook's mock socket checks;
- staged package layout, config parsing and systemd unit validation.

MMD `0.1.5` passed:

- source syntax checks;
- API table, private-bus bridge, libmm-glib-facing mock path and SIT simulator
  chain tests;
- staged package layout and systemd unit validation.

Initially, three optional tests skipped because the builder did not have the
upstream ModemManager introspection XML or libmm-glib Python typelib installed.
After the owner installed only the non-daemon test packages `modemmanager-dev`
and `gir1.2-modemmanager-1.0` (which brought in `libmm-glib0`), the MMD suite
was rerun and passed with no skips. The `modemmanager` daemon package was not
installed and no ModemManager process was running. No service was started.

The builder does not have `pacman` or `makepkg`, so it did not emit an Arch
package archive. Both upstream `test/all` scripts did exercise each package's
actual `install` staging function. These packages are Python and shell; no
native compilation step is declared in either PKGBUILD. The later Manjaro build below covers archive creation.

## Result on the Manjaro ARM guest

The same package trees and simulator were copied into a private `/tmp` subtree
and all tests ran as UID 65534 (`nobody`). Temporary files stayed in that
subtree. No service, system D-Bus, radio or modem device was accessed.

SIT `test/all` passed the same checks listed above. MMD `test/all` passed its
API, private-bus bridge, libmm-glib client and SIT-chain tests. Only the
ModemManager XML comparison skipped because the guest does not have the XML
files installed. Its `python-gobject`, `libmm-glib` and ModemManager GI typelib
were present. `python-dbus` was absent but is not imported by either package
or their tests.

The initial guest lacked `gzip` and `strip`. The separate Manjaro build
root below used signed `gzip` and `binutils` packages. The three resulting
archives stayed outside the phone lab. The Akita device policy dependencies
are still missing.

## Optional Debian conformance packages

The initial isolated Debian run skipped the libmm-glib client checks and
upstream interface-XML comparison because the matching GI typelib and XML
files were not installed. Debian Trixie packages
`gir1.2-modemmanager-1.0` (GI data; it depends on the shared `libmm-glib0`) and
`modemmanager-dev` (contains the ModemManager D-Bus interface XML under
`/usr/share/dbus-1/interfaces`) provide those optional test inputs. They are
library/introspection and development packages, not the `modemmanager` daemon.
With those packages present, all MMD checks passed without
skips. See the [Debian package details](https://packages.debian.org/trixie/introspection/gir1.2-modemmanager-1.0)
and [development package file list](https://packages.debian.org/trixie/arm64/modemmanager-dev/filelist).

## Relevance to LTE data on akita

The [SIT data helper](bearer/) owns the selected rmnet link and route.
The package configures NetworkManager to leave those interfaces unmanaged.
MMD provides a ModemManager-compatible D-Bus API. It conflicts with the
regular ModemManager daemon because both claim the same bus name. MMD's
connection state does not guarantee a route, DNS or a working voice stack.
The [Pixel 8 Pro results](contract/PORTING.md) require a different kernel
and are separate from these Akita package tests.

## Manjaro archives from signed source

The official signed Omamobile source snapshot above was also built offline in
an isolated ARM64 Manjaro root using its normal PKGBUILDs. `makepkg --nodeps`
passed package checks and created private archives for `omamobile-modem`
`0.1.30-1`, `omamobile-modem-sit` `0.3.58-1`, and `omamobile-mmd` `0.1.5-1`.
`--nodeps` was used only to check archive construction; nothing was installed
and these archives do not form a complete akita dependency closure. The SIT
suite ran all 333 tests with `tools/sit-sim`, then passed its staged install,
sleep-hook and unit checks. MMD's test uses its own private D-Bus bus and fake
SIT daemon. Its full source-chain test also passed against the built SIT
source after adding a private repository-layout symlink; the only remaining
skip was the optional ModemManager XML comparison. No system D-Bus, modem or
phone was accessed. The builder had only
private synthetic `/dev` nodes, private procfs/devpts, and a separate mount
namespace; it did not bind host `/dev` or `/sys`.

With the package source trees already staged under `ROOT/home/builder/{sit,mmd}`
and the simulator at `ROOT/home/builder/tools/sit-sim`, the additional complete
MMD private-bus/chain test can be repeated without installing either archive:

```sh
sudo mkdir -p "$ROOT/home/packages"
sudo ln -s ../builder/sit "$ROOT/home/packages/omamobile-modem-sit"
sudo chroot --userspec=builder:builder "$ROOT" /usr/bin/env \
  HOME=/home/builder TMPDIR=/home/builder/tmp PYTHONDONTWRITEBYTECODE=1 \
  SIT_SIM=/home/builder/tools/sit-sim /usr/bin/bash -c \
  'cd /home/builder/mmd && ./test/all'
```

The pinned `omamobile-gnss` source lacks the prebuilt shim that its
PKGBUILD requires. A separate [source-only compatibility build](../rootfs/BUILD-TEST-DEPS.md)
produced the missing inputs. Normal dependency checks, all four upstream
package tests and packaging then passed for `omamobile-gnss 0.2.14-1` in a
private ARM64 Manjaro root. No NDK download, package installation or device
access was required. The test had no vendor extract, so it skipped
`gps.xml` generation. This verifies the GNSS package build only.

MMD itself is native Python userspace, so MMD does not need an Android NDK.
That does not remove the device modem control dependency: SIT still talks to
the modem through Omamobile's CP support, including the `omamobile-modem`
runtime and device policies. The staged akita package set still lacks the
required `omamobile-modem-policy` and `omamobile-sitd-policy`; no other Pixel
device's policy is suitable. The upstream package chain is thus buildable in
part, but not ready to install or activate on akita.

The reproducible private-root build script is
[`build-arch-chain-in-chroot.sh`](build-arch-chain-in-chroot.sh). It rejects
paths other than the dedicated disposable root, requires a separate mount
namespace, rejects a symlink or mountpoint root, validates its standard
synthetic device nodes, and only mounts private procfs and devpts. It does not
install packages or start services.

## Akita modem-policy dependency

The pinned modem and SIT package manifests require two virtual capabilities:
`omamobile-modem-policy` and `omamobile-sitd-policy`. At this source pin,
[`omamobile-device-akita/PKGBUILD`](https://github.com/omamobile/omamobile/blob/a82ee83a248784fe6cb8bd1c4b726eae1473d6e9/packages/omamobile-device-akita/PKGBUILD)
provides only `omamobile-device`. Its package stages akita storage, USB,
NetworkManager, power-key and rescue support; it has no modem or SITD vendor
policy files. Its own install script enables the USB rescue only. The package
therefore cannot satisfy the cellular package dependency closure.

The virtuals in other device packages name device-specific contracts, not
generic permission to run the modem stack. Cheetah provides both, blacklists
its GS201 CP driver until its guarded workflow, and adds a SITD dependency on
`omamobile-modem.service`; the same package links the modem boot target into a
default wants directory. Tegu provides both but uses its own `omamobile-tegu-
modem.service`, an explicit attended opt-in starter, and a SITD `Requisite=` on
that custom service. Those files do not establish akita compatibility. See
the pinned [cheetah package](https://github.com/omamobile/omamobile/tree/a82ee83a248784fe6cb8bd1c4b726eae1473d6e9/packages/omamobile-device-cheetah),
[tegu package](https://github.com/omamobile/omamobile/tree/a82ee83a248784fe6cb8bd1c4b726eae1473d6e9/packages/omamobile-device-tegu),
and [akita package](https://github.com/omamobile/omamobile/tree/a82ee83a248784fe6cb8bd1c4b726eae1473d6e9/packages/omamobile-device-akita).

Run the source-only structural audit against an extracted checkout of that
commit:

```sh
python3 cellular/validate_policy_source.py \
  /path/to/omamobile/packages/omamobile-device-akita
```

It reads `PKGBUILD`, `device.conf`, and the package's `vendor/` tree without
executing package code. It blocks a missing provider, missing modem/SITD
payload, wrong device identity, prior-board names in policy payloads,
placeholder/no-op content, and default modem/SITD wants links. A passing
structural result still says operational readiness is unproven; it cannot
certify kernel, CP firmware, NV or hardware behavior. Tests cover the current
missing akita contracts, a prior-board provider, disabled/no-op placeholders,
default-enabled links, and this non-operational result. No policy or default
start unit is supplied by this audit.
