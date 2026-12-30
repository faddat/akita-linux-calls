# Try a direct connection across networks

Use this mode when both people have Internet access and trust each other
with their network addresses. It works with the same [Iroh core](core/)
in the Mac, iOS, Android and GTK clients. Build both sides from this
revision. Leave the apps open. Only one person needs to send an invite.

| What you want | Selection on both devices | Invite |
| --- | --- | --- |
| A shared private network, USB link or [Android hotspot](android/hotspot/) | Local network, then choose this device’s address | `mm1.` |
| Keep the conversation on a relay | Internet relay with the direct option off | `mmr1.` |
| Let Iroh try a direct path and use a relay when necessary | Internet relay with **Try a direct connection** on | `mmp1.` |

The local option needs no Internet connection. Both Internet options use
[n0’s public relays](https://docs.iroh.computer/add-a-relay) for development
and testing. The relay can see IP addresses, endpoint IDs, traffic timing
and volume. The two Internet modes share one ID on the same installation.
The local ID is separate. Messages and audio are encrypted between peers.

**After Connect and Accept, either person may learn the other’s local
and public IP addresses.** This includes attempted connections that end
up using a relay. A VPN may leave some interfaces reachable. If you want
to keep these addresses from the other person, leave the direct option
off and start a relay-only share. A direct route still uses Internet
services for setup and can change during the conversation.

## Start a conversation

<p>
  <img src="../../docs/screens/mac-peer-setup.png" width="49%" alt="Voice Lab on a Mac with direct connections and test calls selected">
  <img src="../../docs/screens/mac-peer-chat.png" width="49%" alt="Conversation showing Direct connection, a delivery receipt and a Call button">
</p>

These Mac views use sample IDs and messages. Look above the chat for
the current route. The relay named in the sidebar handles invitations.

1. Select **Internet relay** on both devices, read the notice and enable
   **Try a direct connection**. The switch starts off. Changing a
   checkbox alone does not start networking.
2. For an optional [Voice Lab call](VOICE.md), **both** people must also
   enable **Allow test calls** (GTK calls this **Allow Internet test
   calls**). Do this after selecting the connection mode. The standard
   apps and the Pixel launcher support text.
3. Choose **Start Internet peer mode** on Apple and Android or **Start
   with direct option** on GTK. Share a single fresh `mmp1.` invite
   privately. Paste it on the other device or use a [QR code](README.md#use-a-qr-image).
   The [optional Mac camera build](apple/#optional-mac-camera) can read
   an invite from a phone that only has a working display.
   On Android, scan or import **before** starting the receiving app’s
   share. After returning from the picker, re-enable the direct option
   and any test calls before starting. An imported invite never dials.
4. Choose **Connect** on the receiving device. Compare every character
   of both full IDs over another trusted channel. The person who shared
   the invite should accept only a match, within 60 seconds. Declining
   ends the attempt. Establishing the second connection can take another
   28 seconds. Confirm the IDs again if asked.
5. Check the current route in the conversation. **Direct** means Iroh
   selected an IP path. **Relay** means it selected a relay. **Checking**
   means no route is confirmed yet. Neither person needs to redial just
   because the label changes. Send a message each way and look for
   **Delivered**. For calls, wait for **Call**, then choose **Answer**
   on the other device. Ending a call keeps chat open.
6. Stop sharing on both sides when finished. This ends the listener,
   invalidates its invite and clears the direct and call choices.

If the start fails, check Internet access and use matching builds.
An old app may reject a peer invite. Never change its prefix. Stop both
shares and create a new invite in the same mode. If the invitation relay
is lost during an independent conversation, that conversation can finish
but the old invitation expires. A relay connection is a valid outcome on
networks that cannot carry direct traffic.

## What happens on the wire

The two listening endpoints use relay transport only and the
`manjaro-mobile/meet/1` application protocol. The existing relay-only
mode uses `manjaro-mobile/chat/1`. No addresses are published through
a public lookup service. The [initial endpoint](core/src/engine.rs)
has no IP transport, even during its handshake. A raw incoming request
or a declined invitation cannot enable IP path discovery.

After both people agree, each side creates a fresh, short-lived Iroh
endpoint. Over the first authenticated stream each side sends a
big-endian 16-bit length followed by a canonical peer invite, at most
256 bytes. Zero means unavailable. Each offer names a fresh ID, a new
16-byte token and one relay from the compiled allowlist. The second
endpoint starts through the expected peer’s relay identity and checks
the QUIC peer ID, `manjaro-mobile/peer/1` protocol and both tokens.
Iroh can now try direct paths. Port mapping and public address lookup
are disabled.

Each side sends a one-byte decision on the first stream. Only two
`0x31` decisions switch chat to the second connection. A transport
failure can produce `0x30` to continue on the first stream. Malformed
offers or invalid decisions abort. The [negotiation](core/src/peer.rs)
never changes the user-visible ID. The [API](API.md#internet-peer-mode)
reports the selected route without sending IP addresses to the client.
The new endpoint is closed at the end of each conversation.

During a session on the new endpoint, a lost direct route can interrupt
audio or delay messages. Iroh can move the connection to a relay while
keeping the original chat open. An available relay may remain selected
after UDP returns. The [path settings](core/src/engine.rs) apply only to
the new endpoint's IP paths.

| Sharing choice | IP idle timeout setting | IP keepalive interval |
| --- | ---: | ---: |
| Text only | 5 s | 1.5 s |
| Internet test calls enabled | 1.5 s | 480 ms |

These settings trade additional probes for faster recovery. Allowing
test calls can use extra battery and data even while you are only typing.
They do not guarantee a time to switch. A completely lost connection
can still end the call. The invitation, LAN and relay-only paths keep
their existing settings.

## Check the software

For an offline test use the [isolated Linux relay lab](tests/peer_lab/).
It creates a separate loopback-only helper and a temporary test relay to
check consent, direct connections and two different fallback cases. Keep
the lab helper out of phone images. The [route-change test](tests/peer_lab/HANDOVER.md)
interrupts both IPv4 and IPv6 UDP during a session. A [diskless ARM64
VM](tests/peer_lab/vm/) can run these experiments with no external
network. The standard host suite runs only the guard and mock tests for
this lab and starts no relay.

The commands below deliberately contact public relays. Use a trusted
[release helper](build/) on a development machine. Both temporary peers
run on that machine. The test checks an initial decline, requests in
both directions, full IDs, route events, Khmer and 4,096-byte messages,
delivery receipts and disconnect. It prints counts without displaying
invites. The optional voice run uses generated samples.

```sh
python3 -IB iroh/chat/tests/peer.py "$CHAT_HELPER" --use-public-relays
python3 -IB iroh/chat/tests/peer.py "$VOICE_HELPER" --use-public-relays --voice --require-direct
```

Omit `--require-direct` to allow either route. `--qr` also exercises the
Linux QR encoder. The [bridge fixture](tests/bridge/) runs Swift and
Java/JNI in separate processes.

### What has been tested

| Setup | Verified |
| --- | --- |
| macOS and an ARM64 Linux guest on the same Mac, two private test identities using public relays for setup | Both selected direct routes in both conversations. The test checked 12 message receipts and received 340 synthetic audio frames. |
| Swift and Java/JNI on macOS | A direct path on both ends, decline, reconnect, Unicode delivery, synthetic call and hangup. |
| Isolated Linux relay with the test-only helper | Declining created no extra registrations. Two accepted sessions used distinct fresh identities. Both text and synthetic audio survived refusal of fresh registrations and worked when UDP was blocked before setup. |
| [Direct path interrupted mid-call](tests/peer_lab/HANDOVER.md) | The same session recovered on the relay. Four ARM64 runs measured gaps of 1.50 to 1.64 seconds. Both peers still received messages after UDP returned. |
| [Android Runtime and the Manjaro root](../../native/compact/wlan/sim/) | The APK bridge and the packaged Linux client completed local chat and synthetic calls over simulated WPA2. This test uses the local profile. |

Two physical phones on different carriers still need their own trial.

This is foreground, one-to-one communication. There is no offline
mailbox, multi-hop forwarding, cellular service or emergency calling.
Neither a relay nor Iroh can create a network where none is available.
