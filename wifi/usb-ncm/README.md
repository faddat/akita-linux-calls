# Virtual Akita NCM link check

`test-configfs-ncm.sh` verifies the NCM-only configfs setup from
`native/init` over the Linux `dummy_hcd` emulator. It creates the same vendor
and product IDs, strings, `ncm.usb0` function and configfs link as Akita init,
then binds that gadget only to `dummy_udc.0`.

Run it as root in a disposable Linux VM with `CONFIG_USB_DUMMY_HCD=m`, configfs
NCM, `cdc_ncm`, and the `ip`, `ping`, and Python 3 tools available. Do not pass
a physical USB controller or USB device into the VM. The script refuses an
existing UDC or name collision, loads `dummy_hcd`, checks that it is the only
UDC, and cleans up its gadget, modules, namespaces, and temporary payload on
exit. It leaves the VM's default interfaces and routes untouched.

```sh
sudo ./wifi/usb-ncm/test-configfs-ncm.sh
```

The script puts only the new gadget and host NCM interfaces into two unique
network namespaces. The gadget side gets `169.254.42.1/16`, matching Akita
init; the host side gets `169.254.42.2/16`. It checks that neither namespace
has a default route, verifies ping, then sends a generated 2 MiB payload over
TCP across NCM and checks its SHA-256 at the receiver.

The Debian 13 ARM64 VM run passed with three ping replies and a 2,097,152-byte
transfer matching SHA-256
`a095cb3ec83a81ee83e4f38668eb366aefef7e5f70160a044994cec435295f4c`.
This verifies configfs setup and data transfer through `dummy_hcd` and the
Linux NCM drivers. It does not verify Akita's DWC3/USB-C role negotiation,
physical cable enumeration, host OS behavior, or the phone's live `usb0` link.

## Early receiver protocol check

To include the early loader's upload rules, pass an unchanged copy of
`native/receive` to the same isolated test:

```sh
sudo ./wifi/usb-ncm/test-configfs-ncm.sh --receiver /path/to/native/receive
```

`test-receive-protocol.sh` runs the server on `169.254.42.1:2222` inside the
phone test namespace and forces sessions to the unchanged `native/receive` in
a small chroot. When packaged Dropbear and static BusyBox are available, it
uses Dropbear's `-c /bin/receive` mode with the same interface bind, address,
port, forwarding limits and SSH window settings as `native/init`. Otherwise
it keeps an OpenSSH per-key forced-command fallback. Set
`AKITA_DROPBEAR_TOOL_ROOT` to a private package root containing
`usr/sbin/dropbear`, `usr/bin/dropbearkey`, `usr/bin/busybox`, and the linked
ARM64 libraries to select the Dropbear path explicitly.

Both modes generate separate one-run Ed25519 host and client keys, bind the
server only to `usb0`/`169.254.42.1` inside the phone namespace, and remove the
keys and chroot on exit. The host side calls `native/board.py`'s
`require_link()` and `ssh_args()` against the real `cdc_ncm` interface and
uses those arguments for the successful upload. It checks rejection of a
wrong command (exit 64), short, altered and overlong streams (exit 65), then
verifies `AKITA_ROOT_VERIFIED`, committed size and digest. Neither test
namespace has a default route.

The successful Dropbear run used only `/usr/sbin/dropbear`, `/usr/bin/dropbearkey`,
`/usr/bin/busybox`, and their shared libraries from the matching Debian ARM64
builder's installed `dropbear-bin 2025.89-1~deb13u2` and
`busybox-static 1:1.37.0-6+b9` packages. No package metadata or keys were
copied and no package download was made. The test payload is a deterministic
1 MiB byte stream, not a bootable SquashFS image; no second boot-stage
SSH/report was run.

The isolated Dropbear/BusyBox run rejected the wrong command with 64 and short,
altered and overlong data with 65. The correct 1,048,576-byte upload returned
`AKITA_ROOT_VERIFIED` and matched SHA-256
`d314d3f392ab9949f8024a234d9d1ada551697a3c09b410d0ec56a5ee5b041f8`.
`native/board.py` accepted the host interface as `cdc_ncm` with the direct
source route, and its pinned-host-key SSH arguments completed that upload.
