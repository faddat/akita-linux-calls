# Iroh calls with two Linux USB headsets

This optional mode sends **live headset audio** between two consenting
people on one private IPv4 LAN. Each person chooses one headset and pins
the other endpoint's public Iroh ID. The [virtual lab](UI.md) has a
separate launcher and uses loopback audio. **No emergency service.**

## Prepare each endpoint

Use an existing Linux graphical session with Python 3, PyGObject, GTK 3,
iproute2, libopus, ALSA and a [duplex USB headset](HEADSET.md). Start at
low volume. The operator must verify which physical device is connected
to the chosen ALSA card. A duplex speakerphone can also identify as a USB
audio device.

Build the [Iroh helper](transport/README.md) on each machine. From the
repository root, set the helper path and create an identity **once** as
the account that will run the dialer.

```sh
binary="$PWD/iroh/transport/target/release/akita-iroh"
install -d -m 0700 "$HOME/.local/state/akita-iroh"
key="$HOME/.local/state/akita-iroh/identity"
"$binary" keygen --key "$key"
```

Save the printed 64-digit **public ID**. Exchange the two IDs through a
trusted channel and compare all digits. Keep each secret key file on its
own machine. Reuse the existing key on subsequent launches.

Check the local IPv4 address and card number.

```sh
ip -brief -4 address show up
cat /proc/asound/cards
```

## Start a call

In an interactive terminal in the graphical session, set `peer_id` to the
other endpoint's public ID. For example, the first machine might use
`192.168.1.17` with the second at `192.168.1.28` and its headset on card 2.
Replace these values with your actual addresses and card number.

```sh
peer_id='REPLACE_WITH_THE_OTHER_PUBLIC_ID'
python3 iroh/client/lan.py --binary "$binary" --key "$key" \
  --peer-id "$peer_id" --bind 192.168.1.17 --peer-addr 192.168.1.28 --card 2
```

On the other machine, swap the addresses and use that machine's key,
headset card and the first machine's public ID. Enter plain IPv4 addresses
without ports. Both endpoints use UDP 7777.

1. Review the peer ID, interface and headset card. Type `START` to enable
   the listener. Press Enter to cancel. The launcher checks the selected
   USB attachment without opening playback or capture.
2. Confirm the full peer ID shown below the address. Tap **Call LAN peer**
   on one screen. Tap **Answer** or **Decline** on the other. Neither side
   starts audio until the call is answered.
3. **Mute** sends silence while microphone capture and incoming playback
   continue. **End call** closes both audio streams. Redial takes another
   tap. After reconnecting a headset, check its card number and relaunch.

## Network scope and verification

The launcher requires two distinct host addresses on the same directly
attached RFC 1918 subnet. It rejects network and broadcast addresses,
gateways, loopback and point-to-point links. It reads local kernel address
and routing data before starting, dialing, accepting and opening audio.
It performs no peer discovery, DNS lookup, relay selection or network
configuration.

The helper authenticates the pinned ID. The peer address is the initial
dialing destination. The launcher does not filter inbound packets by
source IP or continuously monitor routes during a call. Use an isolated
LAN or host firewall if traffic must stay on a particular network.

Run `python3 -B iroh/tests/test_lan.py -v` for offline checks. These use
mock routes, widgets and audio workers. They cannot verify a physical USB
headset, production network path or support for USB host mode on a Pixel.
