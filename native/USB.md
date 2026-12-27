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
