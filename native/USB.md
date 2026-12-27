# Private USB RAM link

[board.py](board.py) defaults to Akita. With no operation it checks the
selected private board directory offline, including its kernel, root digest,
device tree and SSH identities. All three profiles require `fdtget`.

```sh
python3 native/board.py /private/akita/board
python3 native/board.py /private/komodo/board --device komodo
python3 native/board.py /private/husky/board --device husky
```

Use only one NCM link at a time. All three profiles share the same IPv4
link-local network. A second `169.254.*` IPv4 address on the host can
make route selection ambiguous, so the tool refuses it.

| Profile | Host | Loader on usb0 | Pinned SSH alias |
| --- | --- | --- | --- |
| akita | 169.254.42.2/16 | 169.254.42.1/16 | akita-private-board |
| komodo | 169.254.43.2/16 | 169.254.43.1/16 | komodo-private-board |
| husky | 169.254.44.2/16 | 169.254.44.1/16 | husky-private-board |

Husky (Pixel 8 Pro) requires its own verified board bundle with a
`-husky-ram-` kernel release. Its report requires the transport record
`husky usb0 169.254.44.1` and the compatible string `google,zuma-husky`.
The profiles reject device trees containing another supported model's
compatible string. A shared SoC name alone cannot identify the board.

The optional operations require a separately booted matching lab and an
already configured, isolated host interface. On Linux the tool checks for
the `cdc_ncm` driver. On macOS it checks an `enN` interface and routing.
The macOS name alone cannot identify a USB driver. Both hosts require the
selected address, a direct route and no default route on that interface.
The tool never configures networking, boots a phone or installs images.

## Existing macOS link-local address

The fixed host addresses above remain the default. If macOS has already
self-assigned a link-local IPv4 address on the isolated USB adapter, add
`--mac-auto-link-local` to one operation with an explicit interface. For
example, for an already running Akita lab on the example interface `en9`,
the following requests a read-only report.

```sh
python3 native/board.py /private/akita/board --mac-auto-link-local --report en9
```

This option needs no administrator rights and changes no network settings.
It checks the current address, which cannot establish how it was assigned.
The selected `enN` must be up, have exactly one IPv4 address with a /16 mask,
and own the host's only IPv4 link-local address. The source must fall in the
[RFC 3927 range](https://www.rfc-editor.org/rfc/rfc3927.html#section-2.1)
from `169.254.1.0` through `169.254.254.255`. All three loader addresses
are excluded. The [macOS route lookup](https://github.com/apple-oss-distributions/network_cmds/blob/main/route.tproj/route.c)
is scoped to the selected interface. A gateway, a different interface or a
default route on the adapter blocks the operation.

SSH binds to that source and still requires the selected board's pinned host
key. Each connection rechecks the link, including the report after upload
and the Akita seat request. A changed source stops the operation.

### Verify the USB gadget and NCM driver

Use both flags below to select the [USB registry and routing table
checks](mac_ncm.py). Substitute your private board directory and the name
of the matching USB interface. This mode skips the scoped `route get` query
and does not open a raw routing socket. It never falls back to the other
mode on failure.

```sh
python3 native/board.py /private/akita/board --mac-auto-link-local --mac-usb-ncm --report en9
```

The helper requires a single matching RAM lab USB gadget. Its product name
must match the board profile. The one Ethernet interface below
`AppleUSBNCMData` must have the selected name in both the registry tree
and its BSD name property. The link must be active, up and running.

The direct /16 route must use the adapter's interface index. An unscoped
/16 on the primary interface is permitted only alongside a scoped USB
route. If a host route for the peer exists, it must be unique and direct
on that same USB interface. A bound UDP socket checks the local endpoint
without sending a datagram. The requested SSH operation still authenticates
the peer against the private board's pinned key. USB descriptors alone
cannot authenticate a handset.

The read-only `--report` operation with both flags passed on a physical
Pixel 8a running the RAM lab with a macOS host. That run did not exercise
`--load-root` or `--start-seat` through this public option.

Run the synthetic checks without contacting a handset or reading live routes.

```sh
python3 -B -m unittest discover -s native/tests -p test_mac_ncm.py
```

## Operations

- `--load-root IFACE` rechecks the SquashFS digest on the open file, binds SSH
  to the host address and sends the root once to the pinned loader on port
  2222. The forced command accepts only `load-root`. The report runs after
  the guest acknowledges verification.
- `--report IFACE` uses port 2223 without uploading. It checks the transport
  record, device tree identity, USB address, kernel release, Manjaro ARM,
  systemd, volatile root, routes and visible storage. These running-system
  checks are unavailable from the early receiver.
- `--start-seat IFACE` remains Akita-only. Komodo and Husky allow only
  offline verification, root upload and the read-only report.

The host checks and SSH behavior have offline fixture coverage. No physical
Komodo or Husky link has been validated by these tests.
