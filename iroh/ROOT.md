# Include Iroh in the Manjaro RAM root

The [RAM-root builders](../native/README.md) leave Iroh out by default.
Opting in installs two terminal commands and the LAN dialer code. Boot does
not generate identities, pair peers, open a listener or start audio. The
[virtual two-guest launcher](UI.md) remains a separate lab mode.

## Pack offline

Use a fresh stage in the disposable Linux ARM64 builder. Bring a trusted
[static transport build](build/README.md) and its recorded SHA-256 digest
to the builder. Compare the digest with the trusted build output, independent
of the transferred file. Run from the repository root as the normal builder
user, adjusting these paths and replacing the digest placeholder.

```sh
export AKITA_IROH_BINARY=/absolute/path/to/akita-iroh
export AKITA_IROH_SHA256='REPLACE_WITH_64_HEX_DIGITS_FROM_THE_TRUSTED_BUILD'
python3 -I native/stage-iroh.py --check
native/assemble-lab.sh "$PWD/manjaro" "$PWD/kernel" "$PWD/private-iroh"
unset AKITA_IROH_BINARY AKITA_IROH_SHA256
```

The same pair works with the usual `native/assemble-ram.sh` command. That
builder shares the packed root between its lab and board directories.
To build the ordinary image, unset **both** variables before assembly.
Empty or partial settings fail. Use a fresh output directory each time.

The helper accepts a regular executable at an absolute path without
symlinks. It requires a matching digest, a little-endian ARM64 ELF with a
file-backed executable entry point, and no dynamic or interpreter segment.
It targets the static `ET_EXEC` output of the linked recipe. The digest
identifies the binary. Use a trusted source checkout for the client files.

The packer copies only these additional files into the image.

- `/usr/local/bin/akita-iroh` is the transport binary.
- `/usr/local/bin/akita-iroh-lan` launches the graphical LAN client.
- `/usr/local/lib/akita/iroh/` contains `lan.py`, `headset.py`, `app.py`,
  `session.py`, `voice.py` and `style.css`.

No Iroh keys, peer files, contacts or configuration directories are copied.
The packer removes these additions from the staging tree after success or
failure. If a hard interruption leaves a reserved path, packing refuses the
stale tree. Inspect the resulting image with
`unsquashfs -ll private-iroh/lab/root.sqfs | grep -E 'akita-iroh|/iroh/'`
or run `python3 -B native/tests/test_stage_iroh.py` for offline fixture tests.

## Use from a graphical terminal

Use the non-root handset session. First confirm a working private IPv4 LAN
and a [duplex USB headset](HEADSET.md). Both people must agree to live audio.
Start at low volume. Create the identity once per RAM session.

```sh
install -d -m 700 "$HOME/.local/state/akita-iroh"
key="$HOME/.local/state/akita-iroh/identity"
akita-iroh keygen --key "$key"
```

Compare both full public IDs through a trusted channel. Keep the key private.
The RAM identity disappears on reboot, so verify any new ID before calling.
For example, replace the peer ID, IP addresses and headset card below.

```sh
akita-iroh-lan --key "$key" --peer-id OTHER_PUBLIC_ID \
  --bind 192.168.1.17 --peer-addr 192.168.1.28 --card 2
```

Review the displayed peer and headset before typing **START** to enable
calls. Press Enter to cancel. The [LAN client](LAN.md) opens live headset
audio only after an answer. Mute sends silence while capture stays open.
End the call to stop audio. This packaging step establishes no hardware,
carrier or emergency-call support.

## Verification

An ARM64 builder produced a private Akita RAM root with the optional
helper. Its extracted boot package reached Manjaro ARM under QEMU.
The unprivileged handset account in each guest could run the installed
LAN command's help and create a fresh private test identity. The installed
transport and four shared dialer files matched the ones provisioned in
the virtual call tests. These checks did not open a physical microphone.
