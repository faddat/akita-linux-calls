// SPDX-License-Identifier: GPL-2.0-only
//! One audio frame per datagram. No packet fragmentation or retransmission.
//! Each active call owns a fresh playout buffer and send clock.

use std::{collections::BTreeMap, time::Duration};

use base64::{Engine, engine::general_purpose::STANDARD};
use serde::{Deserialize, Deserializer, de::Error};
use tokio::time::Instant;

use super::{Codec, adpcm};
use crate::Result;

const PCM: usize = 640;
const HEADER: usize = 12;
pub(super) const PERIOD: Duration = Duration::from_millis(20);
const MAX_AGE: Duration = Duration::from_millis(120);
const CAPACITY: usize = 6;

impl Codec {
    pub(crate) const fn packet_size(self) -> usize {
        HEADER
            + match self {
                Self::Pcm => PCM,
                Self::Adpcm => adpcm::SIZE,
            }
    }

    fn magic(self) -> &'static [u8; 4] {
        match self {
            Self::Pcm => b"MMV1",
            Self::Adpcm => b"MMV2",
        }
    }
}

pub(super) type Samples = Box<[u8; PCM]>;

// Linux's Python client shares CLOCK_MONOTONIC with the helper. A Rust
// Instant has no stable representation outside its own process.
#[cfg(target_os = "linux")]
fn monotonic_ns() -> Option<u64> {
    let mut ts = libc::timespec {
        tv_sec: 0,
        tv_nsec: 0,
    };
    // SAFETY: ts is writable, correctly sized and lives for the whole call.
    if unsafe { libc::clock_gettime(libc::CLOCK_MONOTONIC, &mut ts) } != 0 {
        return None;
    }
    u64::try_from(ts.tv_sec)
        .ok()?
        .checked_mul(1_000_000_000)?
        .checked_add(u64::try_from(ts.tv_nsec).ok()?)
}

#[cfg(target_os = "linux")]
pub(super) fn deadline_ns(expires: Instant, now: Instant) -> Option<u64> {
    // A clock failure is a missed deadline. Never fall back to a wall clock.
    let remaining = expires.saturating_duration_since(now).as_nanos() as u64;
    Some(
        monotonic_ns()
            .and_then(|t| t.checked_add(remaining))
            .unwrap_or(0),
    )
}

#[cfg(not(target_os = "linux"))]
pub(super) fn deadline_ns(_: Instant, _: Instant) -> Option<u64> {
    None
}

#[cfg(target_os = "linux")]
pub(super) fn fresh(deadline: u64) -> bool {
    monotonic_ns().is_some_and(|now| now < deadline && deadline - now <= 80_000_000)
}

#[cfg(not(target_os = "linux"))]
pub(super) fn fresh(_: u64) -> bool {
    // A different process clock origin must never authorize stale audio.
    false
}

pub(super) fn decode<'de, D: Deserializer<'de>>(d: D) -> std::result::Result<Samples, D::Error> {
    let data = String::deserialize(d)?;
    if data.len() == 856 {
        let mut bytes = Box::new([0; PCM]);
        if matches!(STANDARD.decode_slice(data, &mut *bytes), Ok(PCM)) {
            return Ok(bytes);
        }
    }
    Err(D::Error::custom("invalid audio"))
}

pub(super) struct Media {
    codec: Codec,
    seq: u32,
    next_send: Option<Instant>,
    played: Option<u32>,
    queue: BTreeMap<u32, (Instant, Box<[u8]>)>,
}

impl Media {
    pub(super) fn new(codec: Codec) -> Self {
        Self {
            codec,
            seq: 0,
            next_send: None,
            played: None,
            queue: BTreeMap::new(),
        }
    }

    pub(super) fn reset(&mut self) {
        *self = Self::new(self.codec);
    }

    pub(super) fn encode(
        &mut self,
        call: u32,
        samples: &[u8; PCM],
        captured: Instant,
        now: Instant,
    ) -> Result<Option<Vec<u8>>> {
        // A short burst accommodates capture scheduling jitter. A backlog
        // should never be drained as a burst of stale speech.
        let oldest = now.checked_sub(2 * PERIOD).unwrap_or(now);
        let slot = self.next_send.unwrap_or(oldest).max(oldest);
        if slot > now || now.saturating_duration_since(captured) > 4 * PERIOD {
            return Ok(None);
        }
        self.next_send = Some(slot + PERIOD);
        let mut out = Vec::with_capacity(self.codec.packet_size());
        out.extend_from_slice(self.codec.magic());
        out.extend_from_slice(&call.to_be_bytes());
        out.extend_from_slice(&self.seq.to_be_bytes());
        match self.codec {
            Codec::Pcm => out.extend_from_slice(samples),
            Codec::Adpcm => out.extend_from_slice(&adpcm::encode(samples)),
        }
        self.seq = self.seq.checked_add(1).ok_or("duration")?;
        Ok(Some(out))
    }

    pub(super) fn receive(&mut self, call: u32, input: &[u8], now: Instant) {
        if input.len() != self.codec.packet_size()
            || &input[..4] != self.codec.magic()
            || input[4..8] != call.to_be_bytes()
        {
            return;
        }
        let seq = u32::from_be_bytes([input[8], input[9], input[10], input[11]]);
        if self.played.is_some_and(|value| seq <= value) || self.queue.contains_key(&seq) {
            return;
        }
        // Reject malformed blocks before they can displace valid ones. Decode
        // only on playout, never at the rate a peer can send datagrams.
        let payload = &input[HEADER..];
        if self.codec == Codec::Adpcm && !adpcm::valid(payload) {
            return;
        }
        self.queue.insert(seq, (now, payload.into()));
        if self.queue.len() > CAPACITY {
            self.played = self.queue.pop_first().map(|entry| entry.0);
        }
    }

    pub(super) fn play(&mut self, now: Instant) -> Option<(u32, Samples, Instant)> {
        // Approximately two frames of jitter tolerance. Bound by age as
        // well as count, including when the event loop has been suspended.
        while let Some((&seq, (when, _))) = self.queue.first_key_value() {
            let age = now.saturating_duration_since(*when);
            if self.queue.len() < 3 && age < 2 * PERIOD {
                return None;
            }
            self.played = Some(seq);
            let (_, (received, payload)) = self.queue.pop_first()?;
            if age < MAX_AGE {
                let samples = match self.codec {
                    Codec::Pcm => payload.try_into().ok()?,
                    Codec::Adpcm => adpcm::decode(&payload)?,
                };
                return Some((seq, samples, received + MAX_AGE));
            }
        }
        None
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn packets(codec: Codec, n: u32) -> Vec<Vec<u8>> {
        let mut sender = Media::new(codec);
        let start = Instant::now();
        (0..n)
            .map(|i| {
                let when = start + i * PERIOD;
                sender
                    .encode(3, &[i as u8; PCM], when, when)
                    .unwrap()
                    .unwrap()
            })
            .collect()
    }

    #[test]
    fn separate_wire_formats_and_independent_relay_blocks() {
        let now = Instant::now();
        let mut direct = Media::new(Codec::Pcm);
        let mut relay = Media::new(Codec::Adpcm);
        let pcm = std::array::from_fn(|i| (i % 151) as u8);
        let local = direct.encode(7, &pcm, now, now).unwrap().unwrap();
        assert_eq!(local.len(), 652);
        assert_eq!(&local[..4], b"MMV1");
        assert_eq!(&local[HEADER..], &pcm);
        // Lose the first relay frame. No state from it is needed by the decoder.
        relay.encode(7, &[0; PCM], now, now).unwrap().unwrap();
        let second = relay.encode(7, &pcm, now, now).unwrap().unwrap();
        assert_eq!(second.len(), 176);
        assert_eq!(&second[..HEADER], b"MMV2\0\0\0\x07\0\0\0\x01");
        assert_eq!(&second[HEADER..], &adpcm::encode(&pcm));
        direct.receive(7, &second, now);
        relay.receive(7, &local, now);
        let mut wrong = second.clone();
        wrong[..4].copy_from_slice(b"MMV1");
        relay.receive(7, &wrong, now);
        for (offset, bad) in [(2, 89), (3, 1), (adpcm::SIZE - 1, 0x10)] {
            let mut invalid = second.clone();
            invalid[HEADER + offset] = bad;
            relay.receive(7, &invalid, now);
        }
        assert!(direct.queue.is_empty() && relay.queue.is_empty());
        relay.receive(7, &second, now);
        let (seq, decoded, expires) = relay.play(now + 2 * PERIOD).unwrap();
        assert_eq!(seq, 1);
        assert_eq!(decoded, adpcm::decode(&second[HEADER..]).unwrap());
        assert_eq!(expires, now + MAX_AGE);
    }

    #[test]
    fn reorder_ignore_duplicates_and_foreign_calls() {
        for codec in [Codec::Pcm, Codec::Adpcm] {
            let now = Instant::now();
            let p = packets(codec, 4);
            let mut m = Media::new(codec);
            m.receive(1, &p[0], now);
            m.receive(3, &p[0][..codec.packet_size() - 1], now);
            let mut malformed = p[0].clone();
            malformed[0] = 0;
            m.receive(3, &malformed, now);
            assert!(m.queue.is_empty());
            m.receive(3, &p[2], now);
            m.receive(3, &p[1], now);
            m.receive(3, &p[2], now);
            assert!(m.play(now).is_none());
            m.receive(3, &p[3], now);
            assert_eq!(m.play(now), Some((1, Box::new([1; PCM]), now + MAX_AGE)));
            m.receive(3, &p[0], now);
            assert_eq!(m.play(now + 2 * PERIOD).unwrap().0, 2);
            assert_eq!(m.play(now + 3 * PERIOD).unwrap().0, 3);
            assert!(m.play(now + 4 * PERIOD).is_none());
        }
    }

    #[test]
    fn no_replay_after_stall_or_overflow() {
        for codec in [Codec::Pcm, Codec::Adpcm] {
            let now = Instant::now();
            let mut m = Media::new(codec);
            for p in packets(codec, 20) {
                m.receive(3, &p, now);
            }
            assert_eq!(m.queue.len(), CAPACITY);
            assert_eq!(m.play(now).unwrap().0, 14);
            assert!(m.play(now + 8 * PERIOD).is_none());
            assert!(m.queue.is_empty());
            let pcm = [0; PCM];
            assert!(m.encode(1, &pcm, now, now + 5 * PERIOD).unwrap().is_none());
            for _ in 0..3 {
                assert!(m.encode(1, &pcm, now, now).unwrap().is_some());
            }
            assert!(m.encode(1, &pcm, now, now).unwrap().is_none());
            assert_eq!(m.seq, 3);
        }
    }
}
