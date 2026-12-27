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
native compilation step is declared in either PKGBUILD. Arch/Manjaro package
archive creation remains to be run with `makepkg` and the PKGBUILD dependencies.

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

`makepkg` is available on the guest, but `makepkg --packagelist` stops before
PKGBUILD metadata output because `gzip` and `strip` are missing. `pacman -Q`
confirmed the `gzip` and `binutils` packages are absent. No package was
installed. The Arch archive build is therefore unverified; source staging and
runtime-mock tests are verified. The guest also does not have
`omamobile-modem`, `omamobile-sitd-policy`, `omamobile-modem-sit`, or
`omamobile-mmd` installed. SIT's PKGBUILD depends on the first two, and the
MMD package depends on SIT. Those device/profile dependencies are separate
from the archive toolchain and remain unresolved for akita.

## Optional Debian conformance packages

The initial isolated Debian run skipped the libmm-glib client checks and
upstream interface-XML comparison because the matching GI typelib and XML
files were not installed. Debian Trixie packages
`gir1.2-modemmanager-1.0` (GI data; it depends on the shared `libmm-glib0`) and
`modemmanager-dev` (contains the ModemManager D-Bus interface XML under
`/usr/share/dbus-1/interfaces`) provide those optional test inputs. They are
library/introspection and development packages, not the `modemmanager` daemon.
After the parent installed those packages, all MMD checks passed without
skips. See the [Debian package details](https://packages.debian.org/trixie/introspection/gir1.2-modemmanager-1.0)
and [development package file list](https://packages.debian.org/trixie/arm64/modemmanager-dev/filelist).

## Relevance to LTE data on akita

`omamobile-modem-sit` is the SIT RIL client and ships a NetworkManager `rmnet`
configuration; its package test covers fake data/bearer behavior. `omamobile-mmd`
provides the ModemManager D-Bus API used by NetworkManager and mobile clients
and depends on SIT `>=0.3.0`. Its package conflicts with the ordinary
`modemmanager` service because the bridge owns the same D-Bus service name.
The package tests assert that the bridge unit itself does not pull in or start
the modem daemon.

This is a useful established client path for data-only use and later VoIP over
the resulting IP bearer. The current packages are not akita support: the SIT
PKGBUILD describes the Pixel 7 Pro, while Omamobile #1271 lists missing shared
husky/akita kernel, device-profile and packaging integration. Upstream's husky
CP-online test is not an LTE data test. Do not install, enable or start these
services on an akita until the device-specific kernel and firmware prerequisites
are supported and a separate attended bring-up is authorized.
