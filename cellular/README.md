# Pixel 8a cellular data and voice

**No SIM session, cellular data or carrier call has been demonstrated with
this Akita build.** The Manjaro root contains a read-only status probe. The
lab kernel leaves modem support out. Separate compiled device trees keep the
modem, PCIe, CPIF and shared-memory nodes disabled.

## What the tests cover

| Layer | Evidence | Limit |
| --- | --- | --- |
| [Kernel interfaces](contract/) | Checked five character ports and 30 raw-IP channel IDs. | Two native Zuma driver matches and three cache-coherency discrepancies remain. |
| [Memory mapping](driver-study/) | A guarded compile experiment selected write-combine mapping for six packet subregions and IPC. | The study prevents unverified hardware setup. Actual DMA ordering and ownership need board tests. |
| [Client packages](OMAMOBILE-BUILD.md) | Built three Manjaro archives and ran 333 SIT tests in isolation. | The Akita device policy and full dependency set are missing. |
| [Status](simulation/) and [Manjaro clients](manjaro-simulation/) | The bridge, mmcli and the probe agreed on simulated LTE. | A connected state does not prove a usable route. |
| [Data path](bearer/) | Synthetic CID 1 used rmnet1 after rmnet0 failed. Private DNS and two-way Opus passed with 48 kbit/s shaping. | The interfaces, carrier traffic and resolver were simulated. |
| [Voice](voice-simulation/) | Six simulated call flows passed on Debian and Manjaro ARM runtimes. | A connected modem without IMS voice registration refused a call before dialing. These tests carry no call audio. |

The [SITD voice indicator](VOICE-STATUS.md) checks recent IMS voice capability
separately. IMS can be registered for SMS alone. On the pinned userspace
stack the SIT data helper manages the raw-IP link and route. NetworkManager
leaves these interfaces unmanaged. MMD can report a connected state and a
fixed rmnet0 label before a usable link exists. Check the route and ordinary
traffic independently. Do not start a second modem owner or probe raw ports.

## Related hardware results

The December [Pixel 8 Pro tests](https://github.com/omamobile/omamobile/blob/a82ee83a248784fe6cb8bd1c4b726eae1473d6e9/device/husky/NOTES.md#L23-L37)
reported real IPv4 traffic and limited VoLTE on a custom kernel. The
[test summary](https://github.com/omamobile/omamobile/blob/a82ee83a248784fe6cb8bd1c4b726eae1473d6e9/docs/MODEM-HUSKY.md)
reports unreliable calls and no verified received speech. The device reset
in one SIM test without the PCIe workaround. Those results belong to a
different build and phone. Track the [Akita porting checklist](contract/PORTING.md)
and [upstream plan](https://github.com/omamobile/omamobile/issues/1271#issuecomment-8120414969).

## Read-only probe

From this directory, run on Linux after a future supported kernel/client install:

```sh
python3 readiness.py
```

The probe checks a bounded local SITD snapshot and summarizes PCI functions, `rmnet*` interface link state, NetworkManager's device state, and ModemManager-visible state when those standard tools are installed. It queries only `nmcli device status` and `mmcli --list-modems` / `mmcli --modem ID`; output is parsed through allowlists and never prints raw client output, operator names/codes, phone numbers, IMSI, ICCID, IMEI, EID, APNs, bearer addresses, or SIM identifiers. It never calls `nmcli connection`, `mmcli --enable`, `--simple-connect`, `--create-bearer`, or any write/activation command. Exit status is 0 if the probe ran, even when the modem is absent; use the printed layer states to tell "not present" from "not ready".

The hardware file roots can be redirected for fixture tests. Tests use fake sysfs and fake `nmcli`/`mmcli` executables, so they do not require a phone or radio access:

```sh
python3 -m unittest discover -s tests -v
```

## Practical acceptance path

1. Wait for upstream's akita-relevant kernel and userspace pieces to be merged and packageable. Verify PCIe/CPIF visibility first; do not start a modem merely to make interfaces appear.
2. Follow the upstream akita/husky stage plan and stop gates. Any live bring-up needs a separate, explicitly authorized, attended phone test with a rollback path.
3. Confirm the supported SIT daemon reports CP online, SIM present, and LTE registered without exposing subscriber identifiers in logs.
4. Verify the selected SIM data bearer, source address and route. Test DNS and ordinary HTTPS on that interface independently.
5. Run a VoIP app over Wi-Fi, then over the proven mobile data bearer. Validate reconnect, suspend/resume, loss of coverage, and audio separately. No emergency-call capability is implied.
