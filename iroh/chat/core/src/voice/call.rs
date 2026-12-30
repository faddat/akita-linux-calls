// SPDX-License-Identifier: GPL-2.0-only
//! Consent and call lifetime. Only a matching answer for a pending call
//! enters Active. Crossed requests never count as answers.

use std::time::Duration;
use tokio::time::Instant;

use super::{Codec, media::Media};
use crate::Result;

pub(super) const DIAL: u8 = 1;
pub(super) const ANSWER: u8 = 2;
pub(super) const HANGUP: u8 = 3;
pub(super) const PULSE: u8 = 4;
const RING: Duration = Duration::from_secs(25);
const BEAT: Duration = Duration::from_secs(2);
const TIMEOUT: Duration = Duration::from_secs(7);
const MAX_ID: u32 = i32::MAX as u32;

#[derive(Debug, Copy, Clone, PartialEq, Eq)]
pub(super) enum Phase {
    Ready,
    Dialing,
    Ringing,
    Active,
}

impl Phase {
    pub(super) fn label(self) -> &'static str {
        match self {
            Self::Ready => "ready",
            Self::Dialing => "dialing",
            Self::Ringing => "ringing",
            Self::Active => "active",
        }
    }
}

#[derive(Default)]
pub(super) struct Change {
    pub(super) send: Option<(u8, u32)>,
    pub(super) announce: bool,
    pub(super) ended: Option<(u32, &'static str)>,
}

impl Change {
    fn control(code: u8, id: u32) -> Self {
        Self {
            send: Some((code, id)),
            ..Self::default()
        }
    }

    fn update(send: Option<(u8, u32)>) -> Self {
        Self {
            send,
            announce: true,
            ended: None,
        }
    }
}

pub(super) struct Call {
    pub(super) id: u32,
    pub(super) phase: Phase,
    pub(super) muted: bool,
    pub(super) media: Media,
    local_next: u32,
    remote_last: u32,
    deadline: Instant,
    beat: Instant,
    capture_after: Instant,
}

impl Call {
    pub(super) fn new(inbound: bool, codec: Codec) -> Self {
        let now = Instant::now();
        Self {
            id: 0,
            phase: Phase::Ready,
            muted: false,
            media: Media::new(codec),
            local_next: if inbound { 2 } else { 1 },
            remote_last: 0,
            deadline: now,
            beat: now,
            capture_after: now,
        }
    }

    fn end(&mut self, reason: &'static str, notify: bool) -> Change {
        let id = self.id;
        self.media.reset();
        self.id = 0;
        self.phase = Phase::Ready;
        self.muted = false;
        Change {
            send: notify.then_some((HANGUP, id)),
            announce: true,
            ended: Some((id, reason)),
        }
    }

    fn active(&mut self, now: Instant) {
        self.phase = Phase::Active;
        self.capture_after = now;
        self.beat = now + BEAT;
        self.deadline = now + TIMEOUT;
    }

    pub(super) fn live(&self, now: Instant) -> bool {
        self.phase == Phase::Active && now < self.deadline
    }

    pub(super) fn can_send(&self, id: u32, captured: Instant, now: Instant) -> bool {
        self.live(now) && self.id == id && !self.muted && captured >= self.capture_after
    }

    pub(super) fn deadline(&self) -> Instant {
        self.deadline
    }

    pub(super) fn dial(&mut self, now: Instant) -> Result<Change> {
        if self.phase != Phase::Ready {
            return Ok(Change::default());
        }
        if self.local_next > MAX_ID {
            return Err("duration");
        }
        self.id = self.local_next;
        self.local_next += 2;
        self.phase = Phase::Dialing;
        self.deadline = now + RING;
        Ok(Change::update(Some((DIAL, self.id))))
    }

    pub(super) fn accept(&mut self, id: u32, now: Instant) -> Change {
        if id != self.id || self.phase != Phase::Ringing {
            return Change::default();
        }
        if now >= self.deadline {
            return self.end("timeout", true);
        }
        self.active(now);
        Change::update(Some((ANSWER, id)))
    }

    pub(super) fn hangup(&mut self, id: u32) -> Change {
        if id != self.id || self.phase == Phase::Ready {
            return Change::default();
        }
        self.end("local", true)
    }

    pub(super) fn mute(&mut self, id: u32, muted: bool, now: Instant) -> Change {
        if self.phase != Phase::Active || self.id != id {
            return Change::default();
        }
        if now >= self.deadline {
            return self.end("timeout", true);
        }
        self.muted = muted;
        self.capture_after = now;
        Change::update(None)
    }

    pub(super) fn remote(&mut self, code: u8, id: u32, now: Instant) -> Result<Change> {
        if !(1..=MAX_ID).contains(&id) {
            return Err("protocol");
        }
        Ok(match code {
            DIAL => {
                if id & 1 == self.local_next & 1 || id <= self.remote_last {
                    return Err("protocol");
                }
                self.remote_last = id;
                match self.phase {
                    Phase::Ready => {
                        self.id = id;
                        self.phase = Phase::Ringing;
                        self.deadline = now + RING;
                        Change::update(None)
                    }
                    // Each of two crossing initiators explicitly rejects
                    // the other request. Neither side can become active.
                    Phase::Dialing => {
                        let mut result = self.end("crossed", false);
                        result.send = Some((HANGUP, id));
                        result
                    }
                    _ => Change::control(HANGUP, id),
                }
            }
            ANSWER if id == self.id && self.phase == Phase::Dialing => {
                if now >= self.deadline {
                    self.end("timeout", true)
                } else {
                    self.active(now);
                    Change::update(None)
                }
            }
            HANGUP if self.id == id => self.end("peer", false),
            PULSE if self.phase == Phase::Active && id == self.id && now < self.deadline => {
                self.deadline = now + TIMEOUT;
                Change::default()
            }
            ANSWER | HANGUP | PULSE => Change::default(),
            _ => return Err("protocol"),
        })
    }

    pub(super) fn tick(&mut self, now: Instant) -> Change {
        if self.phase != Phase::Ready && now >= self.deadline {
            return self.end("timeout", true);
        }
        if self.phase == Phase::Active && now >= self.beat {
            self.beat = now + BEAT;
            return Change::control(PULSE, self.id);
        }
        Change::default()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn no_implicit_answer_even_for_crossed_requests() {
        let t = Instant::now();
        let mut a = Call::new(false, Codec::Pcm);
        let mut b = Call::new(true, Codec::Pcm);
        assert_eq!(a.dial(t).unwrap().send, Some((DIAL, 1)));
        assert_eq!(b.dial(t).unwrap().send, Some((DIAL, 2)));
        assert_eq!(a.remote(DIAL, 2, t).unwrap().ended, Some((1, "crossed")));
        assert_eq!(b.remote(DIAL, 1, t).unwrap().ended, Some((2, "crossed")));
        for endpoint in [&mut a, &mut b] {
            for id in [1, 2] {
                assert!(!endpoint.remote(ANSWER, id, t).unwrap().announce);
                assert!(!endpoint.accept(id, t).announce);
                assert!(!endpoint.remote(HANGUP, id, t).unwrap().announce);
            }
            assert_eq!(endpoint.phase, Phase::Ready);
        }
        assert_eq!(a.dial(t).unwrap().send, Some((DIAL, 3)));
        b.remote(DIAL, 3, t).unwrap();
        assert!(!b.dial(t).unwrap().announce);
        assert!(!b.remote(ANSWER, 3, t).unwrap().announce);
        assert_eq!(b.phase, Phase::Ringing);
    }

    #[test]
    fn late_answer_and_invalid_control_do_not_connect() {
        let t = Instant::now();
        let mut c = Call::new(true, Codec::Pcm);
        c.remote(DIAL, 1, t).unwrap();
        assert_eq!(c.accept(1, t + RING).ended, Some((1, "timeout")));
        assert!(c.remote(DIAL, 1, t).is_err());
        assert!(c.remote(DIAL, 2, t).is_err());
        assert!(c.remote(ANSWER, 0, t).is_err());
        assert!(c.remote(DIAL, u32::MAX, t).is_err());
        assert!(c.remote(99, 1, t).is_err());
        c.dial(t).unwrap();
        assert!(!c.accept(2, t).announce);
        assert_eq!(
            c.remote(ANSWER, 2, t + RING).unwrap().ended,
            Some((2, "timeout"))
        );
        assert_eq!(c.phase, Phase::Ready);
    }

    #[test]
    fn muted_calls_need_heartbeats_too() {
        let t = Instant::now();
        let mut c = Call::new(false, Codec::Pcm);
        c.dial(t).unwrap();
        assert!(!c.mute(1, true, t).announce);
        assert!(c.remote(ANSWER, 1, t).unwrap().announce);
        assert!(c.mute(1, true, t).announce);
        assert_eq!(c.tick(t + BEAT).send, Some((PULSE, 1)));
        c.remote(PULSE, 1, t + BEAT).unwrap();
        assert!(c.tick(t + TIMEOUT).ended.is_none());
        assert!(c.muted);
        assert!(c.live(t + TIMEOUT));
        assert!(!c.live(t + TIMEOUT + BEAT));
        c.remote(PULSE, 2, t + TIMEOUT).unwrap();
        // A late valid heartbeat cannot resurrect an expired call.
        c.remote(PULSE, 1, t + TIMEOUT + BEAT).unwrap();
        assert_eq!(c.tick(t + TIMEOUT + BEAT).ended, Some((1, "timeout")));
        assert!(!c.muted);
        assert_eq!(c.id, 0);
        assert_eq!(c.phase, Phase::Ready);
    }

    #[test]
    fn queued_unmute_cannot_renew_a_dead_call() {
        let t = Instant::now();
        let mut call = Call::new(false, Codec::Pcm);
        call.dial(t).unwrap();
        call.remote(ANSWER, 1, t).unwrap();
        assert!(call.mute(1, true, t).announce);
        let change = call.mute(1, false, t + TIMEOUT);
        assert_eq!(change.ended, Some((1, "timeout")));
        assert_eq!(call.phase, Phase::Ready);
    }

    #[test]
    fn no_queued_audio_across_answer_or_unmute() {
        let t = Instant::now();
        let before = t - Duration::from_millis(1);
        let mut c = Call::new(true, Codec::Pcm);
        c.remote(DIAL, 1, before).unwrap();
        assert!(!c.can_send(1, before, t));
        c.accept(1, t);
        assert!(!c.can_send(1, before, t));
        assert!(c.can_send(1, t, t));
        assert!(!c.can_send(1, t, t + TIMEOUT));
        c.mute(1, true, t);
        assert!(!c.can_send(1, Instant::now(), Instant::now()));
        c.mute(1, false, Instant::now());
        assert!(!c.can_send(1, before, Instant::now()));
        assert!(c.can_send(1, Instant::now(), Instant::now()));
    }

    #[test]
    fn old_actions_are_inert_across_calls() {
        let t = Instant::now();
        let mut c = Call::new(false, Codec::Pcm);
        c.remote(DIAL, 2, t).unwrap();
        assert_eq!(c.hangup(2).send, Some((HANGUP, 2)));
        c.remote(DIAL, 4, t).unwrap();
        assert!(!c.accept(2, t).announce);
        assert_eq!(c.accept(4, t).send, Some((ANSWER, 4)));
        assert_eq!(c.phase, Phase::Active);
        assert!(!c.mute(2, true, t).announce);
        assert!(!c.hangup(2).announce);
        assert!(!c.remote(HANGUP, 2, t).unwrap().announce);
        assert_eq!(c.remote(DIAL, 6, t).unwrap().send, Some((HANGUP, 6)));
        assert!(!c.muted);
        assert_eq!(c.phase, Phase::Active);
        assert_eq!(c.remote(HANGUP, 4, t).unwrap().ended, Some((4, "peer")));
        assert_eq!(c.phase, Phase::Ready);
    }

    #[test]
    fn redial_preserves_codec_but_retires_queued_audio_and_mute() {
        for (codec, magic) in [(Codec::Pcm, b"MMV1"), (Codec::Adpcm, b"MMV2")] {
            let t = Instant::now();
            let mut c = Call::new(false, codec);
            c.dial(t).unwrap();
            c.remote(ANSWER, 1, t).unwrap();
            let stale = c.media.encode(1, &[42; 640], t, t).unwrap().unwrap();
            c.media.receive(c.id, &stale, t);
            c.mute(1, true, t);
            assert!(!c.can_send(1, t, t));
            c.hangup(1);
            let next = t + Duration::from_millis(50);
            assert_eq!(c.dial(next).unwrap().send, Some((DIAL, 3)));
            c.remote(ANSWER, 3, next).unwrap();
            assert!(c.can_send(3, next, next));
            assert!(!c.can_send(3, t, next));
            c.media.receive(c.id, &stale, t);
            assert!(c.media.play(next).is_none());
            let fresh = c
                .media
                .encode(c.id, &[0; 640], next, next)
                .unwrap()
                .unwrap();
            assert_eq!(&fresh[..4], magic);
            assert_eq!(&fresh[4..8], &3u32.to_be_bytes());
            assert_eq!(&fresh[8..12], &[0; 4]);
        }
    }
}
