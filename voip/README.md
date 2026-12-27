# Wi-Fi VoIP on native Manjaro ARM

This adds a standard SIP voice path for the Pixel 8a's native Manjaro ARM
userspace. It is separate from the experimental cellular modem and audio
device-tree work: SIP calls need working Wi-Fi and a working Linux audio
capture/playback path, but do not prove cellular calling, IMS, emergency
calling, or hardware audio routing.

## Install

On Manjaro ARM (AArch64), install the maintained repository client and ALSA
diagnostics:

```sh
sudo pacman -S baresip alsa-utils
```

The package manager installs the client and its runtime dependencies. The
Manjaro ARM `baresip` 3.9.0 package inspected for this project includes the
ALSA, Opus, G.711, account/menu, WAV source, and WAV dump modules used here.
Its package dependencies supply `libre`, `alsa-lib`, `opus`, and `libsndfile`.
No AUR package, service, daemon, or proprietary dependency is required.

Copy `config/` into `~/.config/baresip-8a/` (or run
`./scripts/setup-user.sh`). Add a provider account in `accounts` using the
format documented in that file, then run:

```sh
baresip -f "$HOME/.config/baresip-8a"
```

The stock config has no provider credentials and does not register anywhere.
Use a SIP provider or PBX that permits ordinary voice calling; no public
dial-out is configured by this project. Protect the account file (the setup
script uses mode 0600). For private SIP providers, prefer their TLS/SRTP
settings when available. Audio uses ALSA's `default` device; run
`arecord -l` and `aplay -l` to inspect devices if it does not open.

The interactive Baresip menu accepts calls and the `d` command dials a SIP
URI. The normal profile only loads SIP/audio modules; it does not load HTTP,
TCP control, MQTT, or DBus control modules. It uses the provider registration
contact mapping and restricts incoming UDP SIP to the registered server's
network address. A direct LAN PBX may require removing `filter_registrar`;
only do that on a trusted LAN or VPN and keep firewall rules scoped to it. Do
not expose SIP/RTP ports to the public Internet.

## Local synthetic call test

`./scripts/test-loopback.sh` runs two real Baresip processes on `127.0.0.1`
with separate SIP ports. It creates DTMF `1` and `5` dual-tone markers and,
when `espeak-ng` is installed, synthetic speech for each endpoint. The WAV
files are the only transmit sources. It checks that each endpoint's Baresip
`sndfile` module wrote non-silent encoded and decoded call audio and that the
far end's DTMF frequencies are present in its decoded stream. It does not open
or record a microphone, contact a provider, or bind a non-loopback network
address; Baresip is explicitly pinned to `127.0.0.1` and the script confirms the RTP
peer addresses are loopback too. Test audio and logs go under
`$TMPDIR/akita-voip-loopback.*` unless `VOIP_TEST_DIR` is set.

Requirements for the test: `baresip`, Python 3, and installed modules
`account.so`, `menu.so`, `uuid.so`, `g711.so`, `aufile.so`, and
`sndfile.so`. `espeak-ng` is optional. Run it as an unprivileged user. The
test is deliberately
loopback-only and does not exercise the Pixel's physical microphone, speakers,
Wi-Fi, suspend, or acoustic echo cancellation.

## Two-guest private Wi-Fi test

`./scripts/test-two-guest.sh` is an opt-in test for the two private QEMU
Manjaro VMs. It requires a supplied SSH config with aliases `akita-one` and
`akita-two`; set `VOIP_SSH_CONFIG` to that file. It refuses to run unless
`akita-one` has `10.77.0.1` on `eth1`, `akita-two` has `10.77.0.2` on `eth1`,
and each route to the other address uses `eth1`. It generates private synthetic
WAVs with Python (DTMF markers plus optional `espeak-ng` speech), starts the
clients bound to those exact private addresses, retrieves decoded WAVs, and
checks the RTP peer address plus decoded signal. Set `VOIP_STIMULI_DIR` to
private WAVs and `VOIP_STIMULI_SPEECH=yes` to use pre-generated speech when
the host has no `espeak-ng`. It never dials a public address. Local logs and
captures stay under `$TMPDIR` unless `VOIP_TEST_DIR` is set. The guests must
already have Baresip installed; the script does not install packages or alter
networking.

```sh
VOIP_SSH_CONFIG=/path/to/private-qemu-ssh-config ./scripts/test-two-guest.sh
```

For a real two-device Wi-Fi check, put both SIP user agents on the same
trusted LAN or VPN and use a local PBX or a provider account. Confirm RTP
reachability, then speak with consent at each endpoint and verify two-way
audio. Do not use live emergency numbers as a test.

## Isolated IP impairment lab

`scripts/test-netem.sh` is for the private Debian AArch64 builder only. It
creates two temporary network namespaces joined by a veth pair on
`10.88.0.0/30`, confirms there are no default routes, then runs a baseline
call and a second call with 80 ms one-way delay, 10 ms jitter, and 1% packet
loss on each namespace veth. Cleanup removes both namespaces and the veth
devices on normal exit or error. It does not apply qdiscs to a host interface,
capture host traffic, or touch a device or radio.

The builder needs Baresip and its `aufile`, `sndfile`, G.711, account, menu,
and UUID modules; Python 3; `espeak-ng`; `iproute2` (including `tc`); and
passwordless `sudo` for temporary namespace setup. Run it inside the private
builder after placing `test-netem.sh`, `validate-netem.py`, and
`make-stimuli.py` together:

```sh
./test-netem.sh
```

Results stay under `/work/voip/resilience/results` by default. Each scenario
has the same `stimuli/` and `alice/`/`bob/` capture layout used by
`native/speech-check.py`. That optional checker needs NumPy, SciPy, and
pystoi in the environment where it is run. This is a repeatable IP impairment
proxy; it does not model cellular coverage, a radio, hiking conditions, or
emergency calling.

## Authenticated local registrar test

`scripts/test-registrar.sh` runs two Baresip clients through a temporary
Kamailio SIP registrar/proxy in two Linux network namespaces joined by one
veth pair. It binds Kamailio to `10.89.0.1:5060`; Baresip binds explicitly
to `10.89.0.2:5060` and `10.89.0.3:5060` using `-n`. There are no default
routes and all signaling and RTP stay on the isolated veth. It uses temporary
SQLite users with synthetic Digest passwords and file-backed espeak/DTMF
audio, so it does not use microphones or real accounts.

The private Debian ARM64 builder needs Baresip with `aufile`, `sndfile`,
`g711`, and `account` modules, plus `iproute2`, Python 3, `espeak-ng`, and the
Kamailio base and SQLite module packages. Extract the Debian packages into
private scratch without installing a system service. The builder needs
`sudo -n` access for temporary network namespaces. From the repository root
on the disposable builder run the following.

```sh
repo=$PWD
scratch=$(mktemp -d)
mkdir "$scratch/pbx"
(cd "$scratch" && apt-get download kamailio kamailio-sqlite-modules)
for deb in "$scratch"/*.deb; do dpkg-deb -x "$deb" "$scratch/pbx"; done
KAMAILIO_ROOT="$scratch/pbx" VOIP_LAB_DIR="$scratch/lab" \
  DIALER_BACKEND="$repo/dialer/backend.py" voip/scripts/test-registrar.sh
```

`make_config` is called for each test account; the test adds only Bob's
`answermode=auto` setting. Without `DIALER_BACKEND`, pre-generated
`accounts-alice` and `accounts-bob` files are used when present, otherwise the
same test-only account lines are created locally.

Kamailio's `auth_db` defaults to reading the `ha1` column. This test uses
a disposable database of plaintext fixtures, so this server config sets
`password_column=password` and `calculate_ha1=1`. The test seeds only fake
credentials in a private temporary SQLite file. The Baresip profiles also
retain the account factory's `outbound=sip:<server>:5060` and
`regint=300` options.

The validator checks the established SIP call, private SDP addresses,
non-zero RTP in both directions, and each peer's decoded speech and DTMF
marker. It writes a private archive under `$VOIP_LAB_DIR/results/` and
removes the namespaces and temporary processes on normal exit or signal.
