# Akita local test dialer

Touch-first GTK 3 front end for a local Baresip test agent. The app starts
Baresip with a generated private profile in a mode-0700 temporary directory.
That profile has a credential-free local identity, binds SIP to `127.0.0.1`,
and loads only the stdio/menu, codec, and ALSA modules. It opens no HTTP, TCP
control, or DBus control listener. It does not dial while text is being typed;
the user must press **Call local extension**.

The extension field accepts a bare local extension (defaults to the local test
peer at `127.0.0.1:5062`) or a SIP URI for the **same host and port**. The default
profile binds to loopback. **Endpoint** opens an opt-in form for a private
Wi-Fi SIP/PBX peer and the phone's exact private IPv4 address; it never binds
all interfaces. Public destinations and several common emergency numbers
are rejected. This blocklist cannot stop a PBX from forwarding calls. Use a
private test server with no external routes. SIP and media here are unencrypted.
Optional account credentials are held only in memory and in the mode-0600
temporary Baresip account file, which is deleted when the app closes. No
provider account is required for loopback tests.

For the isolated two-VM lab only, launch with `--lab-peer 1` on `10.77.0.1`
or `--lab-peer 2` on `10.77.0.2`. Each mode fixes the remote to the opposite
lab VM and its paired extension (`1002` or `1001`), binds Baresip to the
selected local lab address with `-n`, and selects mono 8 kHz G.711 PCMU. The
endpoint form is disabled and calls to any other destination are rejected.
Keep that lab network blocked from outside access.

## Runtime packages

On Manjaro ARM install `baresip`, `python`, `python-gobject`, and `gtk3`.
Audio playback/capture depends on the Baresip ALSA module and the device's
working ALSA default. No account file or provider credentials are required
for loopback tests. Run:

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

The UI was rendered through Xvfb at 360 by 660 logical pixels, including the
private endpoint form and explicit lab mode. Preview images are kept in private
scratch rather than in the source tree.
