# Iroh Calls on Phosh

This GTK 3 dialer pairs Alice in guest 1 with Bob in guest 2. The two
virtual guests use a direct Iroh connection and [virtual audio](AUDIO.md).
It has no phone number entry, carrier calling or emergency service.

Tap **Call Bob** or **Call Alice**. The other guest can **Answer** on the
left or **Decline** on the right. Either guest can end the call. **Mute**
at the top right sends encoded silence while virtual capture and incoming
playback continue. Tap **Unmute** to resume sending audio.

## Startup and call lifetime

Keep `app.py`, `session.py`, `style.css` and `voice.py` together in the
guest. The lab launcher supplies Python 3 with GTK 3 via PyGObject, a Phosh
session, the [transport](transport/README.md) executable and a provisioned
key file. The guest 1 command has this form.

```sh
python3 app.py --binary "$binary" --key "$local_key_file" \
  --peer-id "$other_guest_public_id" --bind 10.77.0.1:7777 \
  --peer-addr 10.77.0.2:7777 --lab-peer 1
```

Guest 2 swaps the addresses, uses its own key file and guest 1's public ID,
and ends the command with `--lab-peer 2`. The client accepts only this address
pair and a 64-digit hexadecimal peer ID. The transport reads the private
key from disk. The UI has no relay or discovery option.

**Ready to call** means the local listener started. Only a tap on **Call**
initiates an outgoing connection. An incoming connection must deliver an
invitation before **Answer** appears. Both sides discard early audio and
open their virtual streams only after the answer. Simultaneous calls get a
busy response. After a disconnect, tap **Call** again to start a fresh call.
If the helper process exits, **Retry Iroh** restarts the listener only.

The UI allows 12 seconds for startup or connecting, five seconds for an
invitation and 30 seconds to answer. Both guests ping every two seconds
during ringing and conversation. Eight seconds without a pong or ten
seconds without an incoming audio datagram during a conversation ends the
call. Local hangup stops audio immediately. Redial waits for the transport
to confirm disconnection. If that takes more than five seconds the UI
offers **Retry Iroh**.

## Offline checks

From the repository root, run `python3 -B iroh/tests/test_session.py -v`.
The tests use fake time, widgets and audio workers, plus a local child
process for pipe framing. They exercise consent, timeouts, decline,
hangup, mute, redial and stale callbacks without opening a socket.

The dialer emits `AKITA_STATE <guest> <state>` and `AKITA_MUTE <guest> <0|1>`
for the [touch controls](../native/test-ui.py) and [mute probe](../native/test-mute.py).
These events report UI state. The synthetic probes in both guests measure
the actual audio path.
