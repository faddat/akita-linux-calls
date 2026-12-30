# Optional foreground calls

The [chat API](API.md) remains available throughout a call. This experiment
requires a build of the Rust core with `--features voice` and a separate
voice-enabled client. The standard applications keep their text-only behavior.
Use a headset. Two people can try calls on a private network or opt into
an Internet test. These calls cannot reach phone numbers or emergency services.

## Try it

For a silent demonstration, use the [compact virtual pair](../../native/compact/#silent-call-preview)
or the [two full Manjaro desktops](../../native/apps/#silent-calls-on-two-desktops).
They exchange deterministic test frames without a microphone, speakers or
an Internet route. Both directions, one-way mute, recovery and text delivery
during a call worked in the virtual pair.

<p>
  <img src="../../docs/screens/call-preview-incoming.png" width="27%" alt="Incoming silent preview with Answer and Decline">
  <img src="../../docs/screens/call-preview-active.png" width="27%" alt="Virtual phone reporting test frames received and a delivered message">
  <img src="../../docs/screens/call-preview-muted.png" width="27%" alt="Mute enabled with chat still visible">
</p>

For actual audio use the [voice build](build/#optional-voice-builds) and the
matching [Apple](apple/#optional-voice-lab), [Android](android/#optional-foreground-voice-calls)
or [Linux](linux/#optional-foreground-voice-lab) client. The Apple and Android
builds have distinct application IDs. An iPhone needs a signed build.
The GTK client requires an explicitly supported duplex USB headset.
Keep the applications in the foreground on the same reachable private network.
Share an invite with one person and [compare the full identities](README.md#send-a-first-message-on-a-local-network).
Choose **Call**, then **Answer** on the other device. Grant microphone
access only if you want a live call. **Mute** stops audio transmission.
On Apple devices the microphone can stay open while muted. Use **End call**
to release audio. The chat stays connected. A lack of received audio for
five seconds displays a notice that clears when frames arrive again.

There is no background ringing, store-and-forward delivery, cellular
service or disconnected mesh routing. The Pixel 8a build still uses
peripheral-only USB, with no proven local capture
or playback path. The older [Iroh Opus tests](../probe/) use a separate
protocol. They cannot answer these calls.

## Test across networks

Use the current Voice Lab on both devices. Both need Internet access and
must stay in the foreground. The relay service can observe the source IPs,
endpoint IDs, timing and traffic volume. Chat and audio travel over the
encrypted Iroh connection between the two peers. The default Internet
mode uses the relay for the entire session. n0's [public relays](https://docs.iroh.computer/add-a-relay)
are for development and testing. Use a private network for the local demo.

1. On **both** devices select **Internet relay** and read the notice.
   Turn on **Allow test calls over relay** before starting sharing.
   The switch is off by default. It applies only until sharing stops.
2. Start the relay on both devices. Send one new `mmr1.` invite privately.
   Compare the full relay IDs over another trusted channel and accept the
   chat. Local IDs and `mm1.` invites are separate.
3. Wait for **Call**. If one person skipped the switch or uses a text
   client, keep chatting or stop sharing on both sides and start again.
   No device switches networks or restarts a session for you.
4. Choose **Call** and **Answer** separately. The sharing switch alone
   cannot open a microphone. Use **End call** to release audio while
   keeping chat, or stop sharing to also clear the relay call choice.

To try a direct path, follow [Internet peer mode](PEER.md) on both
devices. Select **Try a direct connection** first, then enable test
calls. Exchange a new `mmp1.` invite. Only enable this with someone
you trust with your public and local IP addresses. The route can
change during a call. The Internet audio format stays the same.

## Client contract

1. Add `"voice":true` only to local `start`. For a relay test with consent
   use `{"type":"start","profile":"relay","dir":"/private/app/mm-chat-relay","relay_voice":true}`.
   Use `"profile":"peer"` with the same Internet voice flag only after
   [additional direct connection consent](API.md#internet-peer-mode).
   Omit both flags for text. Reject unknown options and do not retry a
   rejected start automatically. Use the ordinary invitation and peer confirmation.
   The voice core exports `int32_t mm_voice_version(void)` returning 1.
   The text build omits this symbol. This is an ABI check. Older voice
   archives can report 1 and still lack relay support. Build all components
   from the same revision. The line-oriented and C transports stay the same.
2. After `connected`, wait for a `voice` event with `state` equal to `ready`
   before offering Call. A peer without support can still chat. No microphone
   or speaker is opened by the core. A chat invitation cannot authorize audio.
3. Require an explicit tap on **Call** or **Answer** before requesting
   microphone access. Recheck the current session and call after the permission
   dialog. On denial, leave chat available and decline pending rings.
   Begin audio only on `active` for a locally authorized call. Do not record,
   persist, analyze or log audio, message contents, session handles or invites.
4. Stop capture, discard queued frames and release playback immediately on
   local end, permission loss, interruption, backgrounding, audio failure,
   `ended`, `unavailable`, chat disconnection or loss of the helper. Reject
   stale permission results and audio callbacks. A user must deliberately
   start or answer another call. Bind every button to its displayed
   session, call and state. Discard actions from replaced controls. If a
   canceled incoming ring displaced a local request, explicitly end a
   subsequent unclaimed `dialing` ID. Stop the whole helper if call control fails.
5. Poll at about 10–20 ms while in a call. Use bounded buffers. Drop late
   audio instead of blocking control or replaying a backlog. Suppress local
   audio submission immediately on Mute. Wait for an unmute acknowledgement
   before resuming submission.

Control events always contain `type`, `peer` (the authenticated chat peer),
`session` (an opaque local 16-digit lowercase hex string), `state`, `call`
and `muted`. Each chat connection gets a fresh local session handle.
The other endpoint has its own handle. Call IDs are positive integers up to
2147483647, or 0 when no call exists. Example event

```json
{"type":"voice","state":"ready","session":"0123456789abcdef","peer":"…","call":0,"muted":false}
```

| State | Meaning |
| --- | --- |
| `ready` | Can place or receive a call |
| `dialing` | Outgoing request awaiting an answer. Allow Cancel |
| `ringing` | Incoming request. Offer Answer and Decline |
| `active` | Both endpoints agreed. Repeated to acknowledge the local mute setting |
| `ended` | Discard this call and its buffers. Wait for `ready` to place another call |
| `unavailable` | Voice stopped or unsupported for this chat |

The optional `reason` on terminal events is diagnostic. Ringing expires
after 25 seconds. Do not automatically retry. Ignore late events for the
wrong session or call. Reset all call state on chat disconnect.

| Command | When to send |
| --- | --- |
| `{"type":"voice_call","session":"0123456789abcdef"}` | Ready, user chose Call |
| `{"type":"voice_accept","session":"0123456789abcdef","call":7}` | User chose Answer for this ring |
| `{"type":"voice_end","session":"0123456789abcdef","call":7}` | Decline, cancel, hang up or abort |
| `{"type":"voice_mute","session":"0123456789abcdef","call":7,"muted":true}` | Set local outgoing audio mute during an active call |
| `{"type":"voice_frame","session":"0123456789abcdef","call":7,"data":"…"}` | One microphone frame, active and unmuted only |

Received audio events include `seq`, a nonnegative integer, in addition to
the fields of a `voice_frame` command. Each `data` represents exactly
640 bytes of little-endian mono signed 16-bit PCM at 16 kHz (320 samples,
20 ms), encoded as 856 ASCII characters in standard padded Base64 without
line breaks. Process these outside text message history. No audio is
acknowledged as a chat message. A dropped packet need not be retransmitted.

The Linux helper includes a local `expires_ns` deadline on incoming frames.
The GTK client supplies this optional field on outgoing frames too, up to
80 ms from capture. Compare it to the system `CLOCK_MONOTONIC` clock in
nanoseconds. Discard expired frames. Never forward local timestamps or
session handles to the other peer.

## Wire format

After chat acceptance the initiator opens a second bidirectional QUIC stream
on the same `manjaro-mobile/chat/1` connection. Both ends require datagram
support. The initiator writes the seven bytes `MMVOICE` and one version
byte. Both sides pin `0x01` for local voice or `0x02` for Internet voice
from their own start options. The receiver echoes those eight bytes only
after checking an exact match. A mismatch or five-second negotiation
timeout leaves text available. A call needs a separate request and answer.

Each reliable control is one byte followed by the 32-bit big-endian call
number. The chat initiator allocates odd numbers from 1, the other peer
even numbers from 2. They increase by two and must fit a positive signed
32-bit integer. A stale answer never opens a new call. Crossed calls are
rejected. An outstanding ring expires after 25 seconds.

| Byte | Control | Effect |
| --- | --- | --- |
| 1 | DIAL | Offer a new call |
| 2 | ANSWER | Accept the matching pending call |
| 3 | HANGUP | Decline, cancel or end |
| 4 | PULSE | Refresh the active peer deadline |

Active peers send a pulse every two seconds and stop after seven seconds
without a matching pulse. This works while muted. Mute is local and has
no wire command. The receiving app cannot infer the reason for silence.

With [Internet peer mode](PEER.md), Iroh may change the selected path
during an active call. The [route-change test](tests/peer_lab/HANDOVER.md)
checks two-way audio and message receipts after a direct path fails.
Expect a gap while Iroh moves to a relay. The seven-second deadline
still applies and a call that times out requires a new offer and answer.

Every 20 ms, one unreliable datagram carries a four-byte ASCII tag, the
call number and a sequence number starting at zero, both big-endian
32-bit integers, followed by the audio block. Rates below are per direction
before QUIC, IP and any relay overhead.

| Session | Tag | Audio | Total bytes | Rate |
| --- | --- | --- | --- | --- |
| Local | `MMV1` | 640 bytes PCM | 652 | 260.8 kbit/s |
| Internet test, both routes | `MMV2` | 164 bytes IMA ADPCM | 176 | 70.4 kbit/s |

Each [ADPCM block](core/src/voice/adpcm.rs) stands alone. The first four
bytes give the first signed sample in little-endian order, a step index
from 0 to 88 and a zero byte. The next 160 bytes contain 319 four-bit
codes, low nibble first, with the final high nibble zero. Reject malformed
headers, padding or lengths. Loss of one packet cannot change how the next
one decodes. The app still submits and receives 640-byte PCM frames.

The six-frame reordering buffer normally holds back about 40 ms and expires frames at
120 ms. Control and outgoing media have separate bounded queues. The
voice-enabled command-line helper ends the session if its output stays
blocked for two seconds.

## Test without live audio

From the repository root, point these commands at trusted local builds.
Tests on loopback use fresh temporary identities and discard them on exit.

```sh
cargo test --manifest-path iroh/chat/core/Cargo.toml --locked --features voice
python3 -IB iroh/chat/tests/voice.py "$VOICE_HELPER" --legacy "$TEXT_HELPER" \
  --timeout --blocked-reader
```

The helper test checks consent, both call directions, expired and stale
commands, mute and resume, text and receipts during a call, reconnects,
blocked output pipes and text fallback with a legacy peer in either role.
The relay pipe check forces a startup error with an empty identity path
before any endpoint opens. It runs offline.

The [virtual Bluetooth headset test](../../audio/headset-lab/) also uses
the ARM64 Linux helper. It measures a different tone in each direction,
checks for silence on the muted uplink, ends the call and answers a
return call. The adapter exists only in that offline VM.

For a short **online** development test, run the following separately.
It connects two temporary peers through public relays and discloses the
metadata above. It uses synthetic samples and no audio devices. Add
`--second /path/to/another/mm-chat` to vary the second trusted helper.

```sh
python3 -IB iroh/chat/tests/relay_voice.py "$VOICE_HELPER" \
  --use-public-relays --with-text-fallback
```

The [Swift/JNI bridge test](tests/bridge/) also accepts `--voice`.
It needs the separate `--use-public-relays` option for an online check.

| Test | What actually runs |
| --- | --- |
| [Two GTK windows and ALSA](linux/#synthetic-testing) | Real Linux windows on separate private displays and a separate file-backed ALSA test |
| [Android and Mac](tests/activity/#silent-calls) | Android activity in Robolectric, offscreen SwiftUI, simulated permission choices and synthetic audio |
| [Swift and ARM64](tests/art/#swift-calls-with-android-or-linux) | Mac Swift bridge paired separately with the APK bridge on ART and the ARM64 Linux helper over two isolated loopbacks |
| [Simulated Wi-Fi](../../native/compact/wlan/sim/#silent-voice-test) | Two ARM Linux peers or Manjaro and the APK's Java and JNI bridge under Android Runtime |
| [Virtual phone pair](../../native/compact/#silent-call-preview) | Two booted Manjaro sessions with the GTK client, on-screen keyboard and test audio |
| [Full app pair](../../native/apps/#silent-calls-on-two-desktops) | Two Manjaro desktops with an additional temporary call launcher and a headless helper test |

These checks do not measure real microphone access, speaker routing, echo,
latency, battery life or radio coverage. Do not depend on this for emergencies.
