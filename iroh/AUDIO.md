# Voice audio in the virtual lab

`client/voice.py` uses Python 3.9 or newer with `ctypes`, `libopus.so.0` and
`libasound.so.2`. The two little-endian Linux guests each need their own
`snd-aloop` card. The client opens **only** `hw:Loopback,0,0` for both capture
and playback. There is no default-device fallback. The synthetic lab probe
uses the paired `hw:Loopback,1,0` endpoint in each guest. Both sides use
8 kHz mono signed 16-bit little-endian PCM.

## Call lifetime

Create a fresh `Voice(on_packet, on_error)` per call. Construction and import
leave audio closed. Call `start()` only once the call is answered. Pass each
incoming binary media datagram to `receive(packet)` for the active call.
Callbacks run on worker threads. Return promptly and dispatch GTK updates
through the main loop. Associate each callback with its originating call so
a delayed event cannot reach the next one.

Use `mute(True)` to keep receiving audio while sending Opus-encoded silence.
The capture stream keeps running to maintain timing. Mute clears waiting
packets, discards any frame spanning the transition and resets the encoder
to clear its lookahead. Unmute also discards the ALSA capture backlog. Clear
any separate UI send queue on both transitions. Frames already handed to
the transport or buffered at the far end may still play.

Call `stop()` on hangup, transport loss and application shutdown. It retires
the instance, clears both queues and signals all workers. PCM workers use
nonblocking I/O with 20 ms waits. Each drops and closes its own handle
without draining playback. The UI waits at most 100 ms for worker joins.
A blocked send callback cannot hold either PCM handle. A worker failure
signals shutdown and reports a single generic error through `on_error(str)`.
The backend writes no audio files or packet logs.

## Media datagrams

Each datagram contains one 20 ms Opus packet for 160 mono samples. The
encoder uses voice mode and a 16 kbit/s target. The 512-byte maximum
includes the five-byte network-order header. The transport handles call
identity and peer authentication outside this format.

| Offset | Bytes | Value |
| --- | --- | --- |
| 0 | 1 | Version 1 |
| 1 | 4 | Unsigned big-endian frame number, starting at zero and wrapping at 2³² |
| 5 | 1–507 | Opus payload |

The sender retains at most four pending packets and drops the oldest on
overflow. Playback uses a 12-frame reorder window. It starts after three
packets or three playout ticks with data waiting. Duplicate and late frames
are ignored. A forward jump outside the window starts a fresh prefill.
For missing packets the decoder uses Opus packet loss concealment for up
to five consecutive ticks, then outputs silence until data returns. Invalid
headers are dropped. Malformed or wrong-duration Opus payloads are
concealed on decode.

## Local checks

From the repository root run `python3 -B iroh/tests/test_voice.py -v`.
Tests use generated tones in memory and the actual Opus library. On macOS
they can use an existing Homebrew Opus installation. On Linux one extra
test opens ALSA's software-only `null` PCM. No test needs a microphone,
speaker, running call, network connection or recording file.

These tests cover the codec, packet order and loss, mute transitions, ALSA
recovery and shutdown. A two-guest test is still needed to measure speech
quality, end-to-end mute attenuation and device closure with `snd-aloop`.
