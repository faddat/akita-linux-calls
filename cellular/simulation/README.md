# SIM-free MMD/readiness integration

This optional integration runs the actual Omamobile MMD bridge, SIT RIL and
`sit-sim` on the Debian ARM64 builder. It uses a private D-Bus socket and
Unix-domain SIT simulator/router sockets. A private mount namespace puts a
temporary filesystem over `/run/dbus`, so the builder's system-bus socket is
not visible to the test. It never starts the ModemManager daemon or Network
Manager, installs packages, or uses a live network/device.

The integration uses the real Debian `mmcli` binary, extracted privately from
the trusted `modemmanager` package (not installed). The `libgudev` dependency
was also downloaded and extracted privately because the builder lacked that
shared library. Those files live only under the builder's
`/work/cellular/simulation/` directory. The harness runs `mmcli` with
`DBUS_SYSTEM_BUS_ADDRESS` pinned to its private bus and the host bus hidden.
It puts a fail-closed `nmcli` shim first in `PATH`, so no host NetworkManager
query can occur. The probe receives empty synthetic sysfs and procfs fixture
roots; reported interface and route absence are intentionally separate from
MMD's simulated bearer state.

## Builder command

From the extracted Omamobile tree, copy the unchanged `cellular/readiness.py`
to `cellular/simulation/readiness.py`, then copy the simulation directory to
`cellular/simulation/` in the extracted tree. The harness finds MMD, SITD, and
`tools/sit-sim` relative to that tree.

On the Debian ARM64 builder, `mmcli` can be staged without installing the
ModemManager daemon. From the simulation directory:

```sh
mkdir -m 0700 -p downloads mmcli-root
cd downloads
apt-get download modemmanager
dpkg-deb -x modemmanager_*.deb ../mmcli-root
ldd ../mmcli-root/usr/bin/mmcli
```

The builder lacked `libgudev-1.0.so.0`, which `ldd` reported as the only
unresolved dependency. Download and extract that library privately, without
installing it:

```sh
apt-get download libgudev-1.0-0
dpkg-deb -x libgudev-1.0-0_*.deb ../mmcli-root
```

Then return to the simulation directory and run:

```sh
cd ..
./run-private.sh
```

The runner requires distinct mount and network namespaces. Before any mount,
it compares both namespace IDs with PID 1. It mounts a temporary filesystem
over `/run/dbus` inside that private mount namespace, so the builder's system
bus socket is hidden. The private network namespace is not used for test
traffic; all MMD/SITD/simulator communication uses Unix sockets.

The test starts the real `omamobile-sitd --bringup` against `tools/sit-sim`,
starts MMD with `--no-polkit` on its private bus, waits for the simulated
connected LTE state, then asks extracted `mmcli` to list/query the modem. It
calls the unchanged readiness probe with empty synthetic sysfs/procfs roots.
The harness only prints sanitized result facts; per-test logs, the simulator
transcript and scratch sockets are removed at teardown. The output does not
claim that a real rmnet interface, default route, NetworkManager device, IP
connectivity or carrier has been tested.

## Result

On the private builder fixture, MMD reported a simulator-backed connected LTE
modem. The real extracted `mmcli` reached it over the private bus. The
ModemManager 1.24.0 key-value output represented access technologies as
`modem.generic.access-technologies.length` and
`modem.generic.access-technologies.value[1]`; it also emitted the unrelated
`modem.3gpp.network-rejection-access-technology` key. The probe now reads only
the indexed `.value[n]` keys, filters each value through its existing
technology allowlist, and ignores both the length and the unrelated
network-rejection field.

Observed probe fields were `state=connected`, `access=lte`, and `signal=0`.
Signal quality was present but the simulator's value was zero. The isolated
network inputs still reported no rmnet interface and no rmnet default route,
and the fail-closed NetworkManager shim reported the query unavailable. This
shows which fields bridge successfully without conflating a fake bearer with
kernel/network state. The field parser changes have focused unit coverage in
`../tests/test_readiness.py`. The run does not validate the `mmcli` path on
Manjaro or any live device.
