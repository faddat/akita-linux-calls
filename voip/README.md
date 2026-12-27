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

`scripts/test-netem.sh` is for a Debian AArch64 Linux test host. It
creates two temporary network namespaces joined by a veth pair on
`10.88.0.0/30`, confirms there are no default routes, then runs a baseline
call and a second call with 80 ms one-way delay, 10 ms jitter, and 1% packet
loss on each namespace veth. Cleanup removes both namespaces and the veth
devices on normal exit or error. It does not apply qdiscs to a host interface,
capture host traffic, or touch a device or radio.

The Linux test host needs Baresip and its `aufile`, `sndfile`, G.711, account,
menu, and UUID modules; Python 3; `espeak-ng`; `iproute2` (including `tc`); and
passwordless `sudo` for temporary namespace setup. From the repository root:

```sh
voip/scripts/test-netem.sh
```

Results stay under `${XDG_STATE_HOME:-~/.local/state}/akita-voip/resilience/results`
by default. Each scenario has the same `stimuli/` and `alice/`/`bob/` capture layout used by
`native/speech-check.py`. That optional checker needs NumPy, SciPy, and
pystoi in the environment where it is run. This is a repeatable IP impairment
proxy; it does not model cellular coverage, a radio, hiking conditions, or
emergency calling.

## Low-bandwidth codec comparison

`scripts/test-codec-bandwidth.sh` runs two file-audio Baresip peers over a
private namespace veth pair and installs one 48 kbit/s TBF qdisc on each
namespace's `eth0` egress. It does not shape the host's interfaces. The
fixtures include synthetic espeak speech and DTMF markers. The tested client
version is Baresip 1.1.0 on Debian ARM64.

The Opus profile uses 48 kHz mono, `opus_bitrate 16000`, `opus_application
voip`, complexity 8, CBR, and disables stereo in both Opus fmtp flags. It
upsamples the 8 kHz fixture to 48 kHz before Baresip reads it. PCMU uses 8 kHz
mono at 64 kbit/s payload, before RTP/IP overhead. The test records SDP,
decoded WAVs, Baresip audio rate, TBF counters, and each veth's packet drops.

Requirements on a Linux test host are Baresip with `opus`, `g711`,
`aufile`, and `sndfile` modules, Python 3, `espeak-ng`, `sox`, `iproute2`, and
passwordless `sudo` for temporary network namespaces. Run it from the
repository root:

```sh
voip/scripts/test-codec-bandwidth.sh
```

For reference-based speech scores, pass a source scenario and a new output
directory to `voip/scripts/prepare-speech-check.py` in a Python environment
with NumPy and SciPy, then run `native/speech-check.py` on each converted
scenario. The converter keeps the original 8 kHz stimulus as reference and
uses polyphase resampling on the 48 kHz Opus decode. In one ARM64 Linux test
run, Opus had no TBF drops (about
34.4/34.6 kbit/s average egress over the full run, including SIP overhead)
and Baresip reported about 16 kbit/s audio each way. Resampled speech scored
0.977/0.981 STOI and 0.874/0.868 correlation, with 20/20 tone windows each
way. PCMU's 64 kbit/s payload exceeded the cap: the veth qdiscs dropped
242/222 packets, Baresip reported about 64 kbit/s transmit and 35.8 kbit/s
receive, and speech scored 0.816/0.916 STOI and 0.601/0.809 correlation.
One PCMU direction fell below the speech check's acceptance threshold.

These values describe this short synthetic call and Linux TBF proxy. They do
not characterize a cellular modem, field conditions, a real Wi-Fi link, or
perceived speech quality on the phone.

## Authenticated local registrar test

`scripts/test-registrar.sh` runs two Baresip clients through a temporary
Kamailio SIP registrar/proxy in two Linux network namespaces joined by one
veth pair. It binds Kamailio to `10.89.0.1:5060`; Baresip binds explicitly
to `10.89.0.2:5060` and `10.89.0.3:5060` using `-n`. There are no default
routes and all signaling and RTP stay on the isolated veth. It uses temporary
SQLite users with synthetic Digest passwords and file-backed espeak/DTMF
audio, so it does not use microphones or real accounts.

The Linux test host needs Baresip with `aufile`, `sndfile`,
`g711`, and `account` modules, plus `iproute2`, Python 3, `espeak-ng`, and the
Kamailio base and SQLite module packages. Extract the Debian packages into a
user-owned state directory without installing a system service. The Linux host
needs `sudo -n` access for temporary network namespaces. From the repository
root run:

```sh
repo=$PWD
state=${XDG_STATE_HOME:-$HOME/.local/state}/akita-voip
mkdir -p "$state/pbx-root" "$state/package-cache"
(cd "$state/package-cache" && apt-get download kamailio kamailio-sqlite-modules)
for deb in "$state/package-cache"/*.deb; do dpkg-deb -x "$deb" "$state/pbx-root"; done
KAMAILIO_ROOT="$state/pbx-root" VOIP_LAB_DIR="$state/registrar" \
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

The validator checks the established SIP call, isolated SDP addresses,
non-zero RTP in both directions, and each peer's decoded speech and DTMF
marker. It writes a local test archive under `$VOIP_LAB_DIR/results/` and
removes the namespaces and temporary processes on normal exit or signal.

## SIP TLS and DTLS-SRTP experiment

`scripts/test-dtls-srtp.sh` tests Baresip SIP over TLS with DTLS-SRTP media
between two peers in temporary Linux network namespaces. It does not install
or start a system service. It creates one-day, self-signed test certificates
inside the run directory, pins the server certificate, verifies the DTLS
fingerprints, and checks two-way synthetic audio. Only namespace veth
addresses are used. There are no default routes or real accounts, microphones, or physical-interface qdiscs.

On Debian ARM64 with Baresip `dtls_srtp`, `g711`, `aufile`, `sndfile`,
`account`, and `menu` modules, Python 3, OpenSSL, `espeak-ng`, `iproute2`, and
passwordless `sudo` for namespaces:

```sh
voip/scripts/test-dtls-srtp.sh
```

The validated positive call used Baresip 1.1.0, libre 2.0.1, and OpenSSL
3.5.10. Both sides logged `DTLS-SRTP complete` with
`AES_CM_128_HMAC_SHA1_80`, verified the negotiated SHA-256 fingerprint, and
decoded about 11.9 seconds of synthetic audio. The TLS signaling used a
certificate pin (`sip_cafile` set to the exact peer certificate) and
`sip_verify_server yes`. A prior manual identity check found that Baresip
rejects a certificate that does not match the configured exact pin.

The test verifies the configured server certificate and encrypted media.
It does not establish mutual TLS authentication. A test of the client
certificate requirement failed, so do not rely on it for caller identity.
The test also does not establish general CA-based hostname validation.
Changing the pinned server certificate requires a deliberate trust update.
These settings apply only to this isolated Debian test. The GTK lab still
uses ordinary SIP and RTP on its private network.
