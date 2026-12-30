# An Iroh call through a virtual Bluetooth headset

Run two calls with generated sound in a disposable ARM64 Linux VM. No
headset, phone, microphone permission, host Bluetooth access or Internet
connection is needed at runtime. **This is a software test.** The
[Pixel 8a](../BLUETOOTH.md) still lacks a verified Bluetooth voice route.

Two virtual controllers pair inside one diskless guest. A software headset
and the unmodified BlueZ daemon negotiate the Hands-Free Profile (HFP)
with BlueALSA as the audio gateway. The gateway uses the Linux
[Mobile Chat](../../iroh/chat/linux/) session and voice controllers with
the test-only [audio adapter](blue_audio.py). Two instances of the real
ARM64 `mm-chat` helper connect over loopback. The VM uses Debian libraries,
without a Manjaro desktop, physical devices or a public relay.

```text
Virtual headset (430 Hz)  ↔  HFP gateway (BlueZ and BlueALSA)
  RFCOMM control + SCO audio               ↕ 8 kHz PCM
Synthetic peer (920 Hz)   ↔  Iroh  ↔  Linux voice client (16 kHz)
```

The two test tones have different frequencies so a local echo cannot pass
as a received call. A complete run checks all of the following.

1. The guest has the expected QEMU board, kernel, command line and device
   inventory. Two H4 links connect PTYs to the private `btvirt` server.
   Both controllers power on. The headset discovers and pairs with the gateway. The
   gateway must advertise its service before the headset can connect.
2. A fresh chat connects between distinct identities. The headset link
   carries no voice samples during ringing. Answering opens both the
   [BlueALSA PCM](https://github.com/arkq/bluez-alsa/blob/v4.3.1/doc/org.bluealsa.PCM1.7.rst)
   source and sink. The adapter checks the service owners, device, HFP-AG
   profile, CVSD selection, format, rate and stream sequence.
3. Both sides receive the other tone. During mute the headset keeps sending
   synthetic samples to the gateway while the far peer must receive **zero**
   microphone frames after the drain interval. Downlink audio continues.
   Resuming restores both directions. A text message and receipt arrive
   during the call.
4. Hangup releases the SCO voice connection. A return call on the same
   chat uses a newer call number, opens a fresh stream and verifies both
   tones again. The far end hangs up. Both clients release audio and both
   helpers exit cleanly. HCI counters must show control and voice traffic
   on both controllers in both directions.

Each measurement drains 0.5 s of queues, then collects 1.2 s of audio.
At least 2,400 samples must cross each headset direction. The
[signal check](iroh_call.py) uses 20 ms windows and rejects missing,
reflected or one-way audio. The H4 bridge counts complete packets.
The emulator forwards SCO packets between endpoints. It cannot measure
radio quality, CVSD over the air, real UART timing, acoustic echo, power
or headset compatibility.

## Run a trusted build

Use a reviewed checkout of this project, Python 3.11+ and
`qemu-system-aarch64`. On Apple Silicon the default accelerator is HVF.
Transfer the private runtime directory with its permissions intact.
The manifest checks integrity only. Verify its digest separately against
the builder's result and use only your own trusted build.

```sh
runtime=/absolute/path/to/runtime
(cd "$runtime" && shasum -a 256 SHA256SUMS && shasum -a 256 -c SHA256SUMS)
python3 -IB audio/headset-lab/run.py "$runtime"
```

The runner requires a private directory (0700) containing exactly
`Image`, `runtime.cpio` and `SHA256SUMS` (0600). It puts a copy and a small
overlay of the current test and client scripts into a temporary directory,
then starts a 768 MiB machine with no disk, host NIC, sound card, USB
passthrough or interactive monitor. All pairing and chat state is temporary.
The host accepts an ordered sequence of fixed success markers and discards
the console. A timeout, panic, missing stage or unexpected marker fails the
test. The runner stops the guest and deletes the temporary directory.

**Never run the guest programs on a host or phone.** The private bus,
pairing agent and fixed controller identities are only for this VM.
The gateway daemon can change audio routing on some Broadcom controllers.
The physical build has no automatic Bluetooth setup. Do not copy the lab's
configurations, credentials or service policy onto a handset.

## Build the runtime

Use a disposable Debian 13 ARM64 builder with the matching, readable
kernel and module tree, a regular unprivileged account and a private
working directory outside the repository. The tested kernel was
`6.12.122+deb13-arm64`. Build prerequisites include `build-essential`,
`pkg-config`, `libglib2.0-dev`, `libdbus-1-dev`, `busybox-static`, `kmod`,
`dbus-daemon`, `python3.13`, `python3-dbus`, `python3-gi`,
`gir1.2-glib-2.0`, `xz-utils`, CA certificates and curl.
Use a trusted, static ARM64 [voice helper](../../iroh/chat/build/#optional-voice-builds).
Set `HELPER` to its absolute path and `HELPER_SHA256` to the digest
recorded when it was built.

These preparation commands need network access to download the
[BlueZ source and checksums](https://www.kernel.org/pub/linux/bluetooth/sha256sums.asc)
and packages from your configured Debian repositories. The tested packages
included BlueZ 5.82 and BlueALSA 4.3.1. Build `btvirt` from 5.88 for SCO
packet forwarding in the emulator's UNIX server. No Bluetooth services
are started and the packages are extracted into a private working tree.

```sh
set -eu
umask 077
repo=$PWD
work=$(mktemp -d "$HOME/hfp.XXXXXXXX")
cd "$work"
mkdir packages tools
curl -fSLO https://www.kernel.org/pub/linux/bluetooth/bluez-5.88.tar.xz
echo '6952c39eb5f8b0ee712cc50ab3bcff03be17c410dd97ca640f4849d9a1653ba3  bluez-5.88.tar.xz' | sha256sum -c -
tar -xf bluez-5.88.tar.xz
(
  cd bluez-5.88
  ./configure --disable-systemd --disable-cups --disable-obex --disable-udev \
    --disable-client --disable-manpages --enable-testing CFLAGS='-O2 -g0 -std=gnu17'
  make -j3 emulator/btvirt
)
(
  cd packages
  apt-get download bluez bluez-test-tools bluez-alsa-utils libasound2-plugin-bluez \
    libbluetooth3 libfreeaptx0 liblc3-1 libldacbt-abr2 libldacbt-enc2 \
    libmp3lame0 libmpg123-0t64 libopus0 libsbc1 libspandsp2t64
)
for package in packages/*.deb; do dpkg-deb -x "$package" tools; done
virt="$work/bluez-5.88/emulator/btvirt"
digest=$(sha256sum "$virt" | cut -d ' ' -f1)
python3 -IB "$repo/audio/headset-lab/build.py" "$work/runtime" --tools "$work/tools" \
  --btvirt "$virt" --btvirt-sha256 "$digest" \
  --helper "$HELPER" --helper-sha256 "$HELPER_SHA256"
(cd runtime && sha256sum -c SHA256SUMS && sha256sum SHA256SUMS)
```

The offline builder queries module dependencies without loading them.
It checks the ELF architecture and reads the dependency headers without
executing the supplied binaries. It uses distribution Python files,
shared libraries and fixed kernel modules including HCI UART, RFCOMM
and the kernel crypto interfaces required by the emulator. The runtime
does not include an init script until `run.py` applies the overlay.
Keep the resulting files out of version control.

For hardware-free fixture tests, from the repository root run

```sh
python3 -IB -m unittest discover -s audio/tests -p 'test_hfp_*.py'
```
