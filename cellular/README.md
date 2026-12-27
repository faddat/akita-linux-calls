# Cellular data readiness for akita

This is a read-only Linux userspace probe and test fixture set for native Manjaro on Pixel 8a (`akita`). It checks whether the expected kernel/network/client layers are visible. It does not start a modem, change radio state, inspect a SIM/eSIM, write a profile, or open a modem endpoint. A successful probe is evidence of visible interfaces and client-reported state only; it is not proof of Internet reachability or emergency calling.

## Current support state

Akita's existing modem device-tree candidate keeps all modem, PCIe and CPIF nodes disabled. It has not been booted. There is therefore no akita kernel-side modem support in this workspace to activate or test. Omamobile's issue [#1271](https://github.com/omamobile/omamobile/issues/1271) is the directly relevant S5300 bring-up plan for husky and akita. Its Dec. 13 update reports CP ONLINE for 300 seconds on a local husky test kernel; it explicitly says SIM, registration, data, texts and calls were not tested. The work still gates phone stages on an open DTZPC/ATU question.

The plan lists existing shared components (`omamobile-modem-sit`, `omamobile-modem`, `omaphone`) and missing device-side integration: the modem PCIe controller/PHY and root-complex entry, akita DT nodes, husky modem chroot profile/client configuration, and package integration. Its completion criteria explicitly include LTE registration and mobile data over `rmnet` on a published kernel and packages. `NetworkManager` did not claim the raw `rmnet` links in the initial CPIF-only stage. Omamobile's `omamobile-mmd` is the planned ModemManager D-Bus compatibility layer; do not assume generic ModemManager has an S5300/SIT backend.

That makes the present boundary clear: a data-only SIM is compatible with the goal (VoIP can use an IP bearer without carrier voice), but akita does not yet have an established, published data bearer to connect to. Do not work around this by probing raw `umts_*` devices or installing another vendor stack. The usable path is the upstream SIT client and its supported MMD/NetworkManager integration once akita's kernel and package pieces land and are tested. SIP/VoIP is a separate application layer and can be evaluated over either Wi-Fi or a proven mobile IP bearer.

## Read-only probe

From this directory, run on Linux after a future supported kernel/client install:

```sh
python3 readiness.py
```

The probe summarizes PCI functions, `rmnet*` interface link state, NetworkManager's device state, and ModemManager-visible state when those standard tools are installed. It queries only `nmcli device status` and `mmcli --list-modems` / `mmcli --modem ID`; output is parsed through allowlists and never prints raw client output, operator names/codes, phone numbers, IMSI, ICCID, IMEI, EID, APNs, bearer addresses, or SIM identifiers. It never calls `nmcli connection`, `mmcli --enable`, `--simple-connect`, `--create-bearer`, or any write/activation command. Exit status is 0 if the probe ran, even when the modem is absent; use the printed layer states to tell "not present" from "not ready".

The hardware file roots can be redirected for fixture tests. Tests use fake sysfs and fake `nmcli`/`mmcli` executables, so they do not require a phone or radio access:

```sh
python3 -m unittest discover -s tests -v
```

## Practical acceptance path

1. Wait for upstream's akita-relevant kernel and userspace pieces to be merged and packageable. Verify PCIe/CPIF visibility first; do not start a modem merely to make interfaces appear.
2. Follow the upstream akita/husky stage plan and stop gates. Any live bring-up needs a separate, explicitly authorized, attended phone test with a rollback path.
3. Confirm the supported SIT daemon reports CP online, SIM present, and LTE registered without exposing subscriber identifiers in logs.
4. Confirm a supported data bearer and route are established through the published MMD/NetworkManager path; test DNS and ordinary HTTPS using the bearer interface. Interface presence alone is insufficient.
5. Run a VoIP app over Wi-Fi, then over the proven mobile data bearer. Validate reconnect, suspend/resume, loss of coverage, and audio separately. No emergency-call capability is implied.

## Existing Omamobile userspace validation

The closest established data path is the Omamobile SIT client plus its
ModemManager D-Bus bridge. The pinned source snapshot, test commands, ARM64
results, and build limitations are in
[OMAMOBILE-BUILD.md](OMAMOBILE-BUILD.md). Both package test suites passed in an
isolated Debian 13 ARM64 builder and on the Manjaro ARM guest, using the
included fake SIT simulator and private D-Bus buses. This validates package
logic and staging; it does not validate akita's kernel, firmware, modem,
carrier, or a real bearer. The Manjaro package archive check still needs the
missing `gzip` and `binutils` tools.

## Sources

- [Omamobile issue #1271: Pixel 8 Pro modem, calls, texts and data](https://github.com/omamobile/omamobile/issues/1271) — shared S5300 prerequisites and current husky test status.
- [Omamobile device status](https://github.com/omamobile/omamobile/blob/main/docs/DEVICES.md) — per-device support status.
- [Omamobile device akita notes](https://github.com/omamobile/omamobile/blob/main/device/akita/NOTES.md) — akita bring-up and package context.
- [Omamobile repository](https://github.com/omamobile/omamobile) — package names and current integration.
- The project top-level README documents the local device-tree study, with modem nodes intentionally disabled and static-only validation limits.
