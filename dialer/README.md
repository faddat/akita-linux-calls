# Akita local test dialer

Touch-first GTK 3 front end for a local Baresip test agent. The app starts
Baresip with a generated private profile in a mode-0700 temporary directory.
That profile has a credential-free local identity, binds SIP to `127.0.0.1`,
and loads only the stdio/menu, codec, and ALSA modules. It opens no HTTP, TCP
control, or DBus control listener. A call starts only after a tap on **Call extension**.

The extension field accepts a bare local extension (defaults to the local test
peer at `127.0.0.1:5062`) or a SIP URI for the **same host and port**. The default
profile binds to loopback. **Endpoint** opens an opt-in form for a private
SIP/PBX peer and the phone's exact private IPv4 address. The SIP socket binds
to this address. Public destinations and several common emergency numbers
are rejected. This blocklist cannot stop a PBX from forwarding calls. Use a
private test server with no external routes. The loopback and private PBX modes use unencrypted SIP and media.
Optional account credentials are held only in memory and in the mode-0600
temporary Baresip account file, which is deleted when the app closes. No
provider account is required for loopback tests.

For the isolated two-VM lab only, launch with `--lab-peer 1` on `10.77.0.1`
or `--lab-peer 2` on `10.77.0.2`. Each mode fixes the remote to the opposite
lab VM and its paired extension (`1002` or `1001`), binds Baresip to the
selected local lab address with `-n`, and selects mono 8 kHz G.711 PCMU. The
endpoint form is disabled and calls to any other destination are rejected.
Keep that lab network blocked from outside access.

For the [registered keypad lab](../native/PBX-BUILD.md), the launcher adds
`--registered` to `--lab-peer`. Each virtual guest consumes one temporary
account, binds its own address and registers with Kamailio at
`10.77.0.3:5060`. The keyed destination must match the paired extension.
The endpoint form stays hidden and a failed registration disables dialing.

The [direct TLS lab](../native/) uses `--tls` with the two fixed virtual
peers. It requires the temporary certificate kit and rejects registered
accounts, other addresses and credentials. The Baresip SIP trace is parsed
in memory only in this anonymous test profile. Only event names and peer
numbers are emitted as TLS markers. Active calls require both a verified
SHA-256 fingerprint and a completed DTLS-SRTP audio handshake. If audio
setup times out, the dialer hangs up.

## Calls, registration and mute

**Low data** in the endpoint form or `--low-data` on the command line selects
only Opus with a mono 16 kbit/s target. Both peers need Opus. Additional packet
headers count toward network traffic. With credentials, the call button waits
for a successful Baresip registration event for the selected account. The UI
shows a failed registration or a stopped SIP process separately.

**Mute** silences the outgoing media while local capture continues. The control
changes to **Unmute** only on Baresip's acknowledgement. An unconfirmed toggle
shows an unknown state and does not toggle again automatically. End the call
to close the streams. The [virtual audio check](../native/test-mute.py) measures
both directions across the toggle.

The two-guest test used Kamailio on an isolated interface at `10.77.0.3:5060`.
Each handset used its own private address (`10.77.0.1` or `10.77.0.2`) and a
one-run account (`1001` or `1002`). Both registered through the GTK form and
placed calls using the keypad. The four received synthetic clips across the
two calls scored 0.970–0.974 STOI. These results cover the private IP path
only. No SIM or real audio device participated.

## Runtime packages

On Manjaro ARM install `baresip`, `python`, `python-gobject`, and `gtk3`.
Audio playback/capture depends on the Baresip ALSA module and the device's
working ALSA default. No account file or provider credentials are required
for loopback tests. Launch from this directory.

```sh
python3 app.py
```

Use `python3 app.py --lab-peer 1` or `python3 app.py --lab-peer 2` only on the
matching isolated test VM.

## Development check

```sh
python3 -m unittest discover -s tests -v
```

The UI does not claim to prove physical microphone/speaker routing. Do not
enter provider credentials or public SIP destinations in this local test app.

## Headless render check

The UI was rendered through Xvfb at 360 by 660 logical pixels. The private
endpoint form, registered calls and direct calls were also exercised in Phosh
with a 360 by 800 logical display. [Screenshots](../docs/screens/) contain
only the virtual extensions.
