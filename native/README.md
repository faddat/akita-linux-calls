# Boot two Manjaro ARM phones in QEMU

For a general desktop and messaging, start with the
[Manjaro Mobile app preview](apps/). It supports one phone, a two-phone
chat, a local Mac client and a headless delivery check. The instructions
below build the smaller voice lab by default.

For an embedded root, on-screen PIN and direct two-phone messaging, see the
[compact build](compact/). Its virtual preview runs with no SSH login.
Its separate Pixel 8a boot package has only passed offline checks.

This diskless test covers the [Pixel 8a, 8 Pro and 9 Pro XL](BOARDS.md).
Two independent AArch64 machines each run an Omamobile-derived Linux kernel, a Manjaro ARM
root, systemd, Phosh and the [GTK dialer](../dialer/). The guests use QEMU
virt hardware. QEMU supplies the device tree, display, USB tablet and Ethernet.
Each guest has a separate ALSA loopback card. The clients use a private Unix socket for their
virtual Ethernet link. They exchange either Iroh QUIC datagrams and control
messages or SIP signaling and RTP media.

**There is no Android userspace in these guests.** They cannot access a phone,
host microphone, SIM, public network or emergency services. Changes to their
root filesystems disappear when powered off. Keep all lab files private.
The root image uses a dated [ARM package repository](../rootfs/). Do not
bridge this lab to an untrusted network.

<p>
  <img src="../docs/screens/ready.png" width="29%" alt="First lab guest ready to call Bob">
  <img src="../docs/screens/incoming.png" width="29%" alt="Second guest receiving Alice's call">
  <img src="../docs/screens/connected.png" width="29%" alt="Call in progress on the direct SIP link">
</p>

## Build once in an ARM64 Linux VM

Use a dedicated disposable Debian 13 ARM64 VM, preferably 8 cores, 12 GiB RAM
and at least 25 GiB free. The build downloads source and packages, executes
upstream build scripts and provisions a chroot as root. Use a normal user with
sudo inside the VM. Do not run the build on a phone. The verified builder used
LLVM 19, a static BusyBox, Dropbear and GNU tools.

```sh
sudo apt-get update
sudo apt-get install git ca-certificates curl file build-essential bc bison flex \
  clang llvm lld libelf-dev libssl-dev libcap2-bin python3 kmod device-tree-compiler \
  busybox-static dropbear-bin openssh-client gzip lz4 zstd cpio rsync squashfs-tools \
  util-linux xz-utils
git clone https://github.com/faddat/akita-linux-calls.git
repo=$(realpath akita-linux-calls)
umask 077
mkdir work
cd work
mkdir kernel
(cd kernel && "$repo/native/fetch-kernel.sh")
JOBS=4 "$repo/native/build-kernel.sh" "$PWD/kernel"
sudo "$repo/rootfs/rebuild-manjaro-arm-rootfs.sh" "$PWD/manjaro" --stage all --mirror mirrorservice
JOBS=3 "$repo/native/assemble-lab.sh" "$PWD/manjaro" "$PWD/kernel" "$PWD/private"
(cd private/lab && sha256sum -c SHA256SUMS)
```

The [kernel fetcher](fetch-kernel.sh) pins the tarball and two config fragments.
The [rootfs recipe](../rootfs/) pins the base image and uses pacman's package
signature checks. Mirror contents may change. Package versions, generated keys,
build timestamps and filesystem ordering can change the image hashes between
runs. This is a build recipe, not a promise of byte-identical releases.

The builder creates `private/lab/` with the kernel, root filesystem, two small
initramfs archives, distinct host identities and a local SSH client key. Only
this directory is needed to run the guests. Transfer it privately to the
QEMU host and preserve permissions, including mode 0700 on the directory
and 0600 on `client`. Never upload these keys, generated archives or images.
The normal lab needs no factory image or Pixel firmware.

## Run on the Mac or another QEMU host

Run from a checkout on the host. Set `lab` to the absolute path of the private
lab directory. You need Python 3.10+, OpenSSH and recent
`qemu-system-aarch64` with the virt machine, user networking, stream sockets,
virtio GPU, USB tablet and PNG support. The verified host used QEMU 11.1 with
Apple Silicon HVF. The guests use 4 GiB each. ARM64 KVM and software CPU
emulation are selectable but unverified.

```sh
lab=/absolute/private/lab
(cd "$lab" && shasum -a 256 -c SHA256SUMS)
python3 native/lab.py "$lab" --mobile --windows
```

Wait for both dialers. Press **Call Bob** on the first guest, **Answer** on
the other, then **End call**. You can reverse the direction or decline.
The audio devices are virtual, so use the speech test below to check what
crossed the network. The windows option requires Cocoa on macOS or GTK on
Linux. For a headless full-size panel, start with `--mobile --portrait`
instead. Control-C in the launcher ends both VMs. Keep the terminal open
during the test.

The [link simulator](WIRE.md) adds optional delay, loss and blackouts.
For [direct Iroh calls](../iroh/), add `--iroh /path/to/akita-iroh`. This
uses pinned endpoint IDs and Opus. A [mixed pair](pair.py) can use a
separate kernel, root and SSH credentials for each guest.

For lower bandwidth with SIP, start a fresh pair with mono Opus on both ends.

```sh
python3 native/lab.py "$lab" --mobile --windows --low-data
```

The Opus audio target is 16 kbit/s. The virtual Ethernet interfaces carried
about 41 kbit/s in each direction during a ten-second call sample. That
includes packet headers. Real network usage varies with transport and
retransmissions. See the [separate bandwidth test](../voip/#low-bandwidth-codec-comparison)
for the comparison under a 48 kbit/s link limit.

For encrypted direct calls, use OpenSSL with IP verification support on
the host. The launcher's `--tls` option is exclusive with `--pbx`.

```sh
python3 native/lab.py "$lab" --mobile --windows --low-data --tls --no-console
```

Each guest [generates its own private key](virtual_tls.py) and a one-day
server certificate in RAM. The pinned SSH sessions carry only the public
certificates between the VMs. The host and peer validate the IP and server
purpose. Baresip listens on TCP 5061 with SIP over TLS and negotiates
DTLS-SRTP for audio. The dialer waits for the verified fingerprint and
audio handshake before showing an active call. This tests TLS server
authentication. It makes no claim about client certificate authentication.

The [call test](test-ui.py) checks the SIP listeners and compares counters
for each call to avoid counting old handshakes. Add `--require-tls` to
reject a plain-mode pair before dialing. An answered call needs fresh
signaling, fingerprint and audio events from both phones. Declining needs
fresh signaling without establishing audio. `--no-console` also tests the
two SSH stages with `console=null` and can be used on its own.

For the full keypad, build the [optional private Kamailio kit](PBX-BUILD.md)
and add `--pbx /absolute/private/kit` to the launcher. The guests register
two temporary accounts with each other. Tap **Call extension** once both
screens show **SIP registered**. Each handset can call only the other
lab extension. No provider sign-up or SIM is involved.

Each guest has an isolated management link with two SSH ports bound to host
loopback (26251 through 26254). The early Dropbear service allows only a
size- and digest-checked root upload. The launcher first probes a forbidden
command and a truncated file, then transfers the correct image. Linux mounts
the SquashFS read-only under a volatile overlay, starts systemd and exposes
a key-only root shell with forwarding disabled. The launcher checks the
kernel, architecture, storage, network routes and packages. For inspection
in another terminal use `ssh -F "$lab/ssh_config" akita-one` or `akita-two`.
Use these commands only with your own private lab files.

To test the normal phone lock screen and home screen, use the
[separate PIN session](SEAT.md) on a fresh boot. The automated call lab
opens directly into the dialer and is confined to the QEMU pair.

## Verify two-way speech and call controls

The test taps real GTK buttons through QEMU's virtual tablet. It waits for
incoming, ringing and connected states, plays different synthetic samples
through each loopback card, records the far end, checks the hangup and
verifies that every loopback PCM is closed. No physical input or sound output
is used. The script refuses non-virtual targets and guests with default routes.
Use a separate **new** output directory for each run. Keep evidence private.

Install eSpeak NG on the host or generate the samples separately on Linux.
Run in a second terminal from the repository with the same `lab` value.

```sh
work=$(mktemp -d)
python3 -m venv "$work/venv"
py="$work/venv/bin/python"
"$py" -m pip install numpy scipy pystoi
"$py" voip/scripts/make-stimuli.py "$work/stimuli"
# The generator must print "yes" for the speech test.
"$py" native/test-ui.py "$lab" "$work/outbound" --stimuli "$work/stimuli"
"$py" native/test-ui.py "$lab" "$work/return" --caller two --stimuli "$work/stimuli"
"$py" native/test-ui.py "$lab" "$work/declined" --decline
"$py" native/test-mute.py "$lab"
```

The mute test measures an independent tone in each direction before, during
and after a tap on **Mute**. The far end must fall by at least 40 dB, the
reverse path must remain audible in the captured samples and both directions
must return after **Unmute**. This control silences transmitted samples.
Local capture stays open during a muted call. Ending the call closes it.

The [speech check](speech-check.py) looks for each expected dual-tone marker
and aligns 5.6 seconds of speech with the opposite clean reference. Each
direction must reach STOI 0.85 and normalized correlation 0.75, exceeding
absolute local self-correlation by at least 0.5. These are engineering gates
for two fixed synthetic clips. They cannot measure acoustic echo, a real
microphone, radio coverage or field reliability. Full-size QMP screenshots
can interrupt audio timing. The test takes them outside the measured speech
window. The [network labs](../voip/) cover direct SIP, delay, jitter and loss.

## Relation to a Pixel

The same kernel build also produces `zuma-akita.dtb`. The actual guest
runs with QEMU's virt tree. Its success does not validate the Pixel tree.
The kernel omits UFS, modem and selected power drivers. The board branch of
[init](init) is a proposed USB CDC-NCM loader. It has no demonstrated
hardware boot. A RAM root does not make the bootloader path write-free.

The [early USB check](check_early_usb.py) takes a built kernel output
directory. It checks the selected Akita USB controller, its suppliers and
built-in networking support before the root is available. The
[packaged handoff test](HANDOFF.md) boots the extracted kernel and all
three concatenated ramdisks with an unavailable initial console. It exercises
both SSH stages over virtual Ethernet. QEMU supplies the device tree.

The [offline packager](../boot/) checks the structure of five Android v4
components separately. `python3.12 native/test-avb.py PACKAGE_DIR AVBTOOL_PY`
tests lab-generated components with a temporary key and the pinned AOSP
tool in a scratch directory. The key and signed results are discarded.
This proves neither manufacturer trust nor an install path. Review the
[recovery constraints](../recovery/) before any hardware work.

## Echo a test voice

With both lab dialers idle, send synthetic audio from the first guest, through
the second guest's receive and transmit path, then back to the first guest.

```sh
"$py" native/echo.py "$lab" --stimuli "$work/stimuli"
```

A separate optional mode uses your computer's **default input and output**.
Use a headset at low volume. Run only on your own isolated virtual guests.
This mode requires a 48 kHz mono-capable input and output. After you type
`TALK` in the terminal it can open the microphone, stream 12 seconds of speech
through the local guests and play the return audio. It does not create
recordings. Keep other people out of microphone range unless they consent.

```sh
"$py" -m pip install sounddevice soxr
"$py" native/echo.py "$lab" --live-headset
```

The live adapter has been exercised with simulated 48 kHz audio in place of
physical devices. Actual microphone permissions, hardware routing and headset
performance depend on the host and remain unverified.

## Private board inputs

The [optional Akita loader deadline](LOADER-TIMEOUT.md) requests a return
to the bootloader after ten minutes without a verified root, when the live
board and reboot support checks pass. It does not ensure recovery.

For offline Akita packaging only, use the [Wi-Fi and Bluetooth staging
tools](../wifi/) with your own matched firmware, then pass a new output
directory. Never distribute the resulting files.

```sh
JOBS=3 "$repo/native/assemble-lab.sh" "$PWD/manjaro" "$PWD/kernel" "$PWD/owner" \
  --owner-firmware /path/to/staged-wifi /path/to/staged-bluetooth
```

Append `--regdb /private/staged-regdb` after the two owner paths to include
the [verified wireless database](../wifi/REGDB.md) and detached signature.
The option checks the signed-database and built-in key settings in the kernel
config and compares both staged files against pinned hashes. Include the
repository's `wifi/stage_regdb.py` on the builder alongside `native/`.
The default build omits these files. No wireless service starts as a result.

The script checks the board compatible and the kernel's storage and modem
settings. It checks the staged digests and admits five named files into
the private root. The manifests establish consistency with the staged
files, not vendor authentication. Wi-Fi and Bluetooth auto-loading is
suppressed. The normal network services remain masked. Opening a login or
running a status command does not request radio activation.

`owner/lab/` is the two-guest test setup. `owner/board/` has the same root,
a separate SSH client and host identity, an Akita tree, the kernel and an
initramfs pinned to that root. Keep the host keys private. Using the guest
tree with QEMU tests userspace only. No command here changes an Android slot,
signs a deployable image or launches a phone installation.

Check the private set locally with Python 3.10+, OpenSSH, LZ4 and `fdtget`.

```sh
python3 native/board.py /absolute/path/to/owner/board
```

The [checker](board_check.py) validates file permissions, manifest hashes,
the kernel release, the root digest and byte length inside the compressed
initramfs, and the SSH identities for both servers. The board and parent
directories must be private. The manifest protects against accidental
mix-ups. Trust only inputs you built yourself.

The optional `--load-root IFACE` mode requires an **already running** Akita
lab kernel and the matching RAM loader. It expects an isolated USB link with
the host at `169.254.42.2/16`, a direct route to `169.254.42.1` and no
default route on that interface. It authenticates the pinned server, sends
only the bound SquashFS to port 2222 and waits for the read-only checks on
port 2223. The `--report IFACE` mode runs only those checks. The tool cannot
start this kernel, configure the host link, change slots or install Linux.
The [dummy USB test](../wifi/usb-ncm/) covers a synthetic upload on Linux.
Physical USB and the pinned report passed on [one Akita](../docs/AKITA-HARDWARE.md).
