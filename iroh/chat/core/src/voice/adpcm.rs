// SPDX-License-Identifier: GPL-2.0-only
//! One self-contained mono IMA ADPCM block per 20 ms at 16 kHz.
//! The first sample and step index are explicit, so loss cannot carry over.

pub(super) const SIZE: usize = 164;
const HEADER: usize = 4;
const STEP: [i32; 89] = [
    7, 8, 9, 10, 11, 12, 13, 14, 16, 17, 19, 21, 23, 25, 28, 31, 34, 37, 41, 45, 50, 55, 60, 66,
    73, 80, 88, 97, 107, 118, 130, 143, 157, 173, 190, 209, 230, 253, 279, 307, 337, 371, 408, 449,
    494, 544, 598, 658, 724, 796, 876, 963, 1060, 1166, 1282, 1411, 1552, 1707, 1878, 2066, 2272,
    2499, 2749, 3024, 3327, 3660, 4026, 4428, 4871, 5358, 5894, 6484, 7132, 7845, 8630, 9493,
    10442, 11487, 12635, 13899, 15289, 16818, 18500, 20350, 22385, 24623, 27086, 29794, 32767,
];
const INDEX: [i32; 8] = [-1, -1, -1, -1, 2, 4, 6, 8];

struct State {
    predictor: i32,
    index: usize,
}

impl State {
    fn code(&self, sample: i32) -> u8 {
        let difference = sample - self.predictor;
        let mut code = if difference < 0 { 8 } else { 0 };
        let mut remaining = difference.abs();
        let step = STEP[self.index];
        for (bit, amount) in [(4, step), (2, step >> 1), (1, step >> 2)] {
            if remaining >= amount {
                code |= bit;
                remaining -= amount;
            }
        }
        code
    }

    // Both sides use the exact IMA shift-and-add rounding at each bit.
    fn advance(&mut self, code: u8) {
        let step = STEP[self.index];
        let mut delta = step >> 3;
        if code & 4 != 0 {
            delta += step;
        }
        if code & 2 != 0 {
            delta += step >> 1;
        }
        if code & 1 != 0 {
            delta += step >> 2;
        }
        if code & 8 != 0 {
            delta = -delta;
        }
        self.predictor = (self.predictor + delta).clamp(i16::MIN as i32, i16::MAX as i32);
        self.index = (self.index as i32 + INDEX[(code & 7) as usize]).clamp(0, 88) as usize;
    }
}

pub(super) fn encode(pcm: &[u8; 640]) -> [u8; SIZE] {
    let predictor = i16::from_le_bytes([pcm[0], pcm[1]]) as i32;
    let mut best = [0; SIZE];
    let mut best_error = i64::MAX;
    // Try every initial step, keeping the lowest index on ties. Reject a
    // candidate as soon as its accumulated squared error cannot improve.
    'candidate: for index in 0..STEP.len() {
        let mut state = State { predictor, index };
        let mut block = [0; SIZE];
        block[..2].copy_from_slice(&pcm[..2]);
        block[2] = index as u8;
        let mut error = 0i64;
        for (i, bytes) in pcm[2..].as_chunks::<2>().0.iter().enumerate() {
            let sample = i16::from_le_bytes(*bytes) as i32;
            let code = state.code(sample);
            state.advance(code);
            let residual = i64::from(sample - state.predictor);
            error += residual * residual;
            if error >= best_error {
                continue 'candidate;
            }
            block[HEADER + i / 2] |= code << ((i % 2) * 4);
        }
        best = block;
        best_error = error;
        if error == 0 {
            break;
        }
    }
    best
}

pub(super) fn valid(input: &[u8]) -> bool {
    // Exactly 319 codes. The last high nibble and the reserved byte are zero.
    input.len() == SIZE && input[2] <= 88 && input[3] == 0 && input[SIZE - 1] & 0xf0 == 0
}

pub(super) fn decode(input: &[u8]) -> Option<Box<[u8; 640]>> {
    if !valid(input) {
        return None;
    }
    let mut state = State {
        predictor: i16::from_le_bytes([input[0], input[1]]) as i32,
        index: input[2] as usize,
    };
    let mut pcm = Box::new([0; 640]);
    pcm[..2].copy_from_slice(&input[..2]);
    for (i, bytes) in pcm[2..].as_chunks_mut::<2>().0.iter_mut().enumerate() {
        let code = (input[HEADER + i / 2] >> ((i % 2) * 4)) & 15;
        state.advance(code);
        bytes.copy_from_slice(&(state.predictor as i16).to_le_bytes());
    }
    Some(pcm)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::f64::consts::TAU;

    fn sample(pcm: &[u8; 640], i: usize) -> i16 {
        i16::from_le_bytes([pcm[2 * i], pcm[2 * i + 1]])
    }

    #[test]
    fn ima_codes_low_nibble_first_and_last_sample() {
        // Hand-computed deltas from a predictor of 0x0123, starting at step 7.
        let mut block = [0; SIZE];
        block[..2].copy_from_slice(&[0x23, 0x01]);
        block[4..12].copy_from_slice(&[0x10, 0x32, 0x54, 0x76, 0x98, 0xba, 0xdc, 0xfe]);
        let pcm = decode(&block).unwrap();
        let offsets = [
            0, 0, 1, 4, 8, 15, 27, 47, 88, 82, 66, 41, 10, -28, -84, -181, -380,
        ];
        for (i, offset) in offsets.into_iter().enumerate() {
            assert_eq!(sample(&pcm, i), 0x0123 + offset);
        }
        let mut last = [0; SIZE];
        last[SIZE - 1] = 7;
        let pcm = decode(&last).unwrap();
        assert_eq!(sample(&pcm, 318), 0);
        assert_eq!(sample(&pcm, 319), 11);
        assert_eq!(encode(&pcm), last);
    }

    #[test]
    fn exact_silence_and_constant_levels() {
        for level in [0i16, i16::MIN, i16::MAX, -1234] {
            let mut pcm = [0; 640];
            for word in pcm.as_chunks_mut::<2>().0 {
                word.copy_from_slice(&level.to_le_bytes());
            }
            let mut expected = [0; SIZE];
            expected[..2].copy_from_slice(&level.to_le_bytes());
            assert_eq!(encode(&pcm), expected);
            assert_eq!(*decode(&expected).unwrap(), pcm);
        }
    }

    #[test]
    fn predictor_and_index_saturate() {
        let mut block = [0; SIZE];
        block[..2].copy_from_slice(&32760i16.to_le_bytes());
        block[2..6].copy_from_slice(&[88, 0, 0xf7, 0x0f]);
        let pcm = decode(&block).unwrap();
        assert_eq!(sample(&pcm, 1), i16::MAX);
        assert_eq!(sample(&pcm, 2), -28669);
        assert_eq!(sample(&pcm, 3), i16::MIN);

        let mut clipped = [0; 640];
        for pair in clipped.as_chunks_mut::<4>().0 {
            pair[..2].copy_from_slice(&i16::MIN.to_le_bytes());
            pair[2..].copy_from_slice(&i16::MAX.to_le_bytes());
        }
        let block = encode(&clipped);
        let pcm = decode(&block).unwrap();
        assert_eq!(sample(&pcm, 0), i16::MIN);
        assert!(sample(&pcm, 319) > 28000);
        assert_eq!(block, encode(&clipped));
    }

    #[test]
    fn reject_malformed_blocks() {
        for length in 0..=SIZE + 1 {
            assert_eq!(decode(&[0; SIZE + 1][..length]).is_some(), length == SIZE);
        }
        for value in 0..=u8::MAX {
            let mut block = [0; SIZE];
            block[2] = value;
            assert_eq!(decode(&block).is_some(), value <= 88);
            block[2] = 0;
            block[3] = value;
            assert_eq!(decode(&block).is_some(), value == 0);
            block[3] = 0;
            block[SIZE - 1] = value;
            assert_eq!(decode(&block).is_some(), value <= 15);
        }
    }

    #[test]
    fn synthetic_voiced_speech_fidelity() {
        // Vary pitch, envelope and harmonics continuously across frame
        // boundaries. Each block is reconstructed in isolation.
        let mut phase: f64 = 0.0;
        let mut signal = 0i64;
        let mut noise = 0i64;
        for frame in 0..64 {
            let mut pcm = [0; 640];
            for (i, bytes) in pcm.as_chunks_mut::<2>().0.iter_mut().enumerate() {
                let t = (frame * 320 + i) as f64 / 16000.0;
                phase += TAU * (162.0 + 48.0 * (TAU * 1.7 * t).sin()) / 16000.0;
                let amplitude = 9000.0 + 6000.0 * (TAU * 4.1 * t).sin();
                let wave = phase.sin() + 0.45 * (3.0 * phase).sin() + 0.2 * (8.0 * phase).cos();
                bytes.copy_from_slice(&((amplitude * wave) as i16).to_le_bytes());
            }
            let block = encode(&pcm);
            let reconstructed = decode(&block).unwrap();
            assert_eq!(pcm[..2], reconstructed[..2]);
            for i in 0..320 {
                let original = i64::from(sample(&pcm, i));
                let residual = original - i64::from(sample(&reconstructed, i));
                signal += original * original;
                noise += residual * residual;
            }
        }
        let snr = 10.0 * (signal as f64 / noise as f64).log10();
        eprintln!("Synthetic voiced signal SNR: {snr:.2} dB");
        assert!(snr > 30.0);
    }
}
