// SPDX-License-Identifier: GPL-2.0-only
//! An optional second stream and lossy media path on an accepted chat
//! connection. No address exchange, new listener or device access.
mod adpcm;
mod call;
mod media;

use std::{
    sync::{Arc, Mutex},
    time::Duration,
};

use base64::{Engine, engine::general_purpose::STANDARD};
use iroh::endpoint::{Connection, RecvStream, SendStream};
use serde::Deserialize;
use serde_json::json;
use tokio::{
    sync::mpsc::{self, error::TrySendError},
    task::JoinHandle,
    time::{Instant, MissedTickBehavior, interval, timeout},
};

use crate::{
    EVENT_CAPACITY, Result,
    engine::{Output, emit},
};
use call::{Call, Change, Phase};
use media::{PERIOD, Samples};

const CONTROL: usize = 5;
const QUEUE: usize = 16;

// The local start option pins one wire version for the entire connection.
// A peer cannot select a different codec, even on a later call.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) enum Codec {
    Pcm,
    Adpcm,
}

impl Codec {
    async fn handshake(
        self,
        inbound: bool,
        send: impl AsyncFnOnce([u8; 8]) -> Result<()>,
        receive: impl Future<Output = Result<[u8; 8]>>,
    ) -> Result<()> {
        let hello = match self {
            Self::Pcm => *b"MMVOICE\x01",
            Self::Adpcm => *b"MMVOICE\x02",
        };
        let verify = async {
            if receive.await? != hello {
                return Err("unsupported");
            }
            Ok(())
        };
        // A new stream is visible only after the initiator sends data.
        // The listener must verify the version before echoing anything.
        if inbound {
            verify.await?;
            send(hello).await
        } else {
            send(hello).await?;
            verify.await
        }
    }
}

// Prefer a pending cancellation over a simultaneous answer. When dialing,
// cancel is local. When ringing (or resuming audio), hangup is remote.
// The pinned stream read belongs to the caller and survives a lost select.
async fn control(
    dialing: bool,
    local: &mut mpsc::Receiver<Request>,
    remote: impl Future<Output = Result<()>>,
) -> Result<Option<Request>> {
    if dialing {
        tokio::select! {
            biased;
            Some(req) = local.recv() => Ok(Some(req)),
            result = remote => result.map(|()| None),
        }
    } else {
        tokio::select! {
            biased;
            result = remote => result.map(|()| None),
            Some(req) = local.recv() => Ok(Some(req)),
        }
    }
}

#[derive(Deserialize)]
#[serde(tag = "type", deny_unknown_fields)]
pub(crate) enum Request {
    #[serde(rename = "voice_call")]
    Dial { session: String },
    #[serde(rename = "voice_accept")]
    Answer { session: String, call: u32 },
    #[serde(rename = "voice_end")]
    End { session: String, call: u32 },
    #[serde(rename = "voice_mute")]
    Mute {
        session: String,
        call: u32,
        muted: bool,
    },
    #[serde(rename = "voice_frame")]
    Frame {
        session: String,
        call: u32,
        #[serde(deserialize_with = "media::decode")]
        data: Samples,
        #[serde(skip, default = "Instant::now")]
        received: Instant,
        #[serde(default)]
        expires_ns: Option<u64>,
    },
}

impl Request {
    fn session(&self) -> &str {
        match self {
            Self::Dial { session }
            | Self::Answer { session, .. }
            | Self::End { session, .. }
            | Self::Mute { session, .. }
            | Self::Frame { session, .. } => session,
        }
    }

    pub(crate) fn check(&self) -> Result<()> {
        let s = self.session();
        if s.len() != 16
            || !s
                .bytes()
                .all(|c| c.is_ascii_digit() || (b'a'..=b'f').contains(&c))
        {
            return Err("invalid_command");
        }
        match self {
            Self::Dial { .. } => Ok(()),
            Self::Answer { call, .. }
            | Self::End { call, .. }
            | Self::Mute { call, .. }
            | Self::Frame { call, .. } => {
                crate::config::valid_tag(*call).map_err(|_| "invalid_command")
            }
        }
    }
}

// One router per Controller. Install only after chat consent. Each new
// connection gets two fresh channels and an independent session handle.
#[derive(Clone, Default)]
pub(crate) struct Router(Arc<Mutex<Option<Dest>>>);

struct Dest {
    control: mpsc::Sender<Request>,
    audio: mpsc::Sender<Request>,
}

pub(crate) struct Calls {
    router: Router,
    task: JoinHandle<()>,
}

impl Drop for Calls {
    fn drop(&mut self) {
        // The chat owns this task. Dropping chat (including a stop during
        // the handshake) must retire the stream and all outstanding audio.
        if let Ok(mut dest) = self.router.0.lock() {
            *dest = None;
        }
        self.task.abort();
    }
}

impl Router {
    pub(crate) fn start(
        &self,
        conn: Connection,
        peer: iroh::EndpointId,
        inbound: bool,
        events: Output,
        codec: Codec,
    ) -> Result<Calls> {
        let (control, rx) = mpsc::channel(QUEUE);
        let (audio, frames) = mpsc::channel(3);
        *self.0.lock().map_err(|_| "lost")? = Some(Dest { control, audio });
        let task = tokio::spawn(async move {
            let Ok(random) = getrandom::u64() else {
                conn.close(0u32.into(), &[]);
                return;
            };
            let side = Side {
                session: format!("{random:016x}"),
                // Keep the user-verified identity when a new per-session
                // endpoint carries the authenticated data connection.
                peer: peer.to_string(),
                conn,
                events,
                codec,
            };
            if let Err(reason) = side.run(inbound, rx, frames).await
                && side.state("unavailable", 0, false, Some(reason)).is_err()
            {
                // Without a way to notify the host, fail closed.
                side.conn.close(0u32.into(), &[]);
            }
        });
        Ok(Calls {
            router: self.clone(),
            task,
        })
    }

    pub(crate) fn submit(&self, request: Request) -> Result<()> {
        let dest = self.0.lock().map_err(|_| "lost")?;
        let Some(dest) = dest.as_ref() else {
            return Ok(());
        };
        if let Request::Frame { .. } = request {
            // Media is lossy. Never queue it ahead of mute or hangup.
            let _ = dest.audio.try_send(request);
            return Ok(());
        }
        match dest.control.try_send(request) {
            Ok(()) | Err(TrySendError::Closed(_)) => Ok(()),
            Err(TrySendError::Full(_)) => Err("busy"),
        }
    }
}

struct Side {
    conn: Connection,
    events: Output,
    codec: Codec,
    session: String,
    peer: String,
}

impl Side {
    fn state(
        &self,
        name: &'static str,
        call: u32,
        muted: bool,
        reason: Option<&'static str>,
    ) -> Result<()> {
        let mut value = json!({
            "type":"voice","peer":self.peer,"session":self.session,
            "state":name,"call":call,"muted":muted,
        });
        if let Some(code) = reason {
            value["reason"] = json!(code);
        }
        emit(&self.events, value)
    }

    async fn negotiate(&self, inbound: bool) -> Result<(SendStream, RecvStream)> {
        if self.conn.max_datagram_size().unwrap_or(0) < self.codec.packet_size() {
            return Err("unsupported");
        }
        let (mut tx, mut rx) = if inbound {
            self.conn.accept_bi().await.map_err(|_| "unsupported")?
        } else {
            self.conn.open_bi().await.map_err(|_| "unsupported")?
        };
        self.codec
            .handshake(
                inbound,
                async |hello| tx.write_all(&hello).await.map_err(|_| "unsupported"),
                async {
                    let mut greet = [0; 8];
                    rx.read_exact(&mut greet).await.map_err(|_| "unsupported")?;
                    Ok(greet)
                },
            )
            .await?;
        Ok((tx, rx))
    }

    fn request(&self, call: &mut Call, req: Request, now: Instant) -> Result<Change> {
        if req.session() != self.session {
            return Ok(Change::default());
        }
        Ok(match req {
            Request::Dial { .. } => call.dial(now)?,
            Request::Answer { call: id, .. } => call.accept(id, now),
            Request::End { call: id, .. } => call.hangup(id),
            Request::Mute {
                call: id, muted, ..
            } => call.mute(id, muted, now),
            Request::Frame {
                call: id,
                data,
                received,
                expires_ns,
                ..
            } => {
                if call.can_send(id, received, now)
                    && expires_ns.is_none_or(media::fresh)
                    && let Some(packet) = call.media.encode(id, &data, received, now)?
                {
                    self.conn.send_datagram(packet.into()).map_err(|_| "lost")?;
                }
                Change::default()
            }
        })
    }

    fn play(&self, call: &mut Call, now: Instant) {
        // Do not let remote media crowd out text, mute or hangup events.
        if let Some((seq, samples, expires)) = call.media.play(now)
            && self.events.capacity() > EVENT_CAPACITY - 4
        {
            let mut value = json!({
                "type":"voice_frame","session":self.session,"call":call.id,
                "seq":seq,"data":STANDARD.encode(&samples[..]),
            });
            // On Linux the last handoff crosses a stdio pipe. Keep the
            // expiry valid even if the reader or its process is suspended.
            if let Some(end) = media::deadline_ns(expires, now) {
                value["expires_ns"] = json!(end);
            }
            let _ = self.events.try_send(crate::Event {
                data: value.to_string(),
                expires: Some(expires),
            });
        }
    }

    async fn apply(&self, call: &Call, change: Change, tx: &mut SendStream) -> Result<()> {
        if let Some((id, reason)) = change.ended {
            // Release local audio before waiting on a slow network.
            self.state("ended", id, false, Some(reason))?;
        }
        if let Some((code, id)) = change.send {
            let mut data = [code; CONTROL];
            data[1..].copy_from_slice(&id.to_be_bytes());
            timeout(Duration::from_millis(800), tx.write_all(&data))
                .await
                .map_err(|_| "timeout")?
                .map_err(|_| "lost")?;
        }
        if change.announce {
            self.state(call.phase.label(), call.id, call.muted, None)?;
        }
        Ok(())
    }

    async fn run(
        &self,
        inbound: bool,
        mut requests: mpsc::Receiver<Request>,
        mut frames: mpsc::Receiver<Request>,
    ) -> Result<()> {
        let (mut tx, mut rx) = timeout(Duration::from_secs(5), self.negotiate(inbound))
            .await
            .map_err(|_| "unsupported")??;
        let mut call = Call::new(inbound, self.codec);
        self.state("ready", 0, false, None)?;
        let mut clock = interval(PERIOD);
        clock.set_missed_tick_behavior(MissedTickBehavior::Skip);
        let mut window = Instant::now();
        let mut count = 0;
        loop {
            let mut data = [0; CONTROL];
            // Keep the same read future until a complete command arrives.
            // A datagram, command or timer can interleave at any byte.
            {
                let read = async { rx.read_exact(&mut data).await.map_err(|_| "lost") };
                tokio::pin!(read);
                loop {
                    let change = tokio::select! {
                        biased;
                        next = control(call.phase == Phase::Dialing, &mut requests, read.as_mut()) => match next? {
                            Some(req) => self.request(&mut call, req, Instant::now())?,
                            None => break,
                        },
                        _ = tokio::time::sleep_until(call.deadline()), if matches!(call.phase, Phase::Dialing | Phase::Ringing) => {
                            call.tick(Instant::now())
                        }
                        _ = clock.tick(), if call.phase == Phase::Active => {
                            let now = Instant::now();
                            let change = call.tick(now);
                            if call.phase == Phase::Active {
                                self.play(&mut call, now);
                            }
                            change
                        }
                        Some(frame) = frames.recv() => self.request(&mut call, frame, Instant::now())?,
                        packet = self.conn.read_datagram() => {
                            let packet = packet.map_err(|_| "lost")?;
                            let now = Instant::now();
                            if call.live(now) {
                                call.media.receive(call.id, &packet, now);
                            }
                            continue;
                        }
                    };
                    self.apply(&call, change, &mut tx).await?;
                }
            }
            let now = Instant::now();
            if now.duration_since(window) >= Duration::from_secs(1) {
                window = now;
                count = 0;
            }
            count += 1;
            if count > 32 {
                return Err("rate");
            }
            let id = u32::from_be_bytes([data[1], data[2], data[3], data[4]]);
            let change = call.remote(data[0], id, now)?;
            self.apply(&call, change, &mut tx).await?;
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::config::Command;

    #[tokio::test(flavor = "current_thread")]
    async fn only_echo_the_configured_version_after_verifying_the_peer() {
        let v1 = *b"MMVOICE\x01";
        let v2 = *b"MMVOICE\x02";
        for (codec, expected, other) in [(Codec::Pcm, v1, v2), (Codec::Adpcm, v2, v1)] {
            for inbound in [true, false] {
                for peer in [
                    Ok(expected),
                    Ok(other),
                    Ok(*b"MMVOICE\x03"),
                    Err("unsupported"),
                ] {
                    let sent = std::cell::Cell::new(None);
                    let result = codec
                        .handshake(
                            inbound,
                            async |hello| {
                                sent.set(Some(hello));
                                Ok(())
                            },
                            async {
                                assert_eq!(sent.get().is_none(), inbound);
                                peer
                            },
                        )
                        .await;
                    let accepted = peer == Ok(expected);
                    assert_eq!(result, if accepted { Ok(()) } else { Err("unsupported") });
                    assert_eq!(sent.get(), (!inbound || accepted).then_some(expected));
                }
            }
        }
    }

    #[tokio::test(flavor = "current_thread")]
    async fn queued_hangup_beats_answer_in_either_direction() {
        let (tx, mut rx) = mpsc::channel(1);
        let session = "0123456789abcdef".to_owned();
        tx.try_send(Request::End {
            session: session.clone(),
            call: 1,
        })
        .unwrap();
        let local = control(true, &mut rx, std::future::ready(Ok(())))
            .await
            .unwrap();
        assert!(matches!(local, Some(Request::End { call: 1, .. })));
        tx.try_send(Request::Answer { session, call: 2 }).unwrap();
        let local = control(false, &mut rx, std::future::ready(Ok(())))
            .await
            .unwrap();
        assert!(local.is_none());
        let mut call = Call::new(false, Codec::Pcm);
        let now = Instant::now();
        call.remote(call::DIAL, 2, now).unwrap();
        call.remote(call::HANGUP, 2, now).unwrap();
        let Some(Request::Answer { call: id, .. }) =
            control(false, &mut rx, std::future::pending())
                .await
                .unwrap()
        else {
            panic!("lost queued response")
        };
        assert!(!call.accept(id, now).announce);
        assert_eq!(call.phase, Phase::Ready);
    }

    #[test]
    fn audio_cannot_fill_a_control_queue_or_wait_on_text() {
        let route = Router::default();
        let (control, mut commands) = mpsc::channel(QUEUE);
        let (audio, mut frames) = mpsc::channel(3);
        *route.0.lock().unwrap() = Some(Dest { control, audio });
        let (input, _reader) = mpsc::channel(1);
        let mut controller = crate::Controller {
            input,
            calls: route,
            stop: None,
            worker: None,
        };
        // Simulate a stalled text stream and saturate both media and text.
        controller
            .submit(br#"{"type":"send","tag":1,"text":"hi"}"#)
            .unwrap();
        assert!(
            controller
                .submit(br#"{"type":"send","tag":2,"text":"busy"}"#)
                .is_err()
        );
        let frame = json!({"type":"voice_frame","call":1,"session":"0123456789abcdef",
            "data": STANDARD.encode([0;640])})
        .to_string();
        for _ in 0..128 {
            controller.submit(frame.as_bytes()).unwrap();
        }
        controller
            .submit(br#"{"type":"voice_mute","session":"0123456789abcdef","call":1,"muted":true}"#)
            .unwrap();
        controller
            .submit(br#"{"type":"voice_end","session":"0123456789abcdef","call":1}"#)
            .unwrap();
        assert!(matches!(
            commands.try_recv(),
            Ok(Request::Mute { muted: true, .. })
        ));
        assert!(matches!(commands.try_recv(), Ok(Request::End { .. })));
        assert!(commands.try_recv().is_err());
        for _ in 0..3 {
            assert!(matches!(frames.try_recv(), Ok(Request::Frame { .. })));
        }
        assert!(frames.try_recv().is_err());
    }

    #[test]
    fn stale_events_disappear_at_the_final_poll_and_stdio_boundary() {
        for blocking in [false, true] {
            let (output, rx) = mpsc::channel(8);
            let mut events = crate::Events(rx);
            output
                .try_send(crate::Event {
                    data: "audio".into(),
                    expires: Some(Instant::now()),
                })
                .unwrap();
            output
                .try_send(crate::Event {
                    data: "end".into(),
                    expires: None,
                })
                .unwrap();
            let value = if blocking {
                events.blocking_recv()
            } else {
                events.try_recv().ok()
            };
            assert_eq!(value.as_deref(), Some("end"));
            assert!(events.try_recv().is_err());
        }
    }

    #[test]
    fn only_well_formed_voice_commands_are_accepted() {
        let valid = json!({"type":"voice_frame","session":"abcdef0123456789",
            "call":1,"data":STANDARD.encode([255_u8;640])});
        let parse = |v: &serde_json::Value| Command::parse(v.to_string().as_bytes());
        assert!(matches!(
            parse(&valid),
            Ok(Command::Voice(Request::Frame { .. }))
        ));
        for (field, value) in [
            ("type", json!("voice_play")),
            ("call", json!(0)),
            ("call", json!(2147483648_u32)),
            ("call", json!("1")),
            ("session", json!("ABCDEF0123456789")),
            ("session", json!("abcdef0123456")),
            ("data", json!("not an audio frame")),
            ("data", json!(STANDARD.encode([0; 639]))),
            ("data", json!(STANDARD.encode([0; 641]))),
            ("received", json!(1)),
            ("extra", json!(false)),
        ] {
            let mut bad = valid.clone();
            bad[field] = value;
            assert!(parse(&bad).is_err(), "unexpected {field}");
        }
        for data in [
            r#"{"type":"voice_call","session":"abcdef0123456789","call":2}"#,
            r#"{"type":"voice_accept","session":"abcdef0123456789"}"#,
            r#"{"type":"voice_mute","session":"abcdef0123456789","call":1,"muted":1}"#,
            r#"{"type":"voice_end","session":"abcdef0123456789","call":1,"call":2}"#,
            r#"{"type":"voice_call","type":"disconnect","session":"abcdef0123456789"}"#,
        ] {
            assert!(Command::parse(data.as_bytes()).is_err());
        }
    }
}
