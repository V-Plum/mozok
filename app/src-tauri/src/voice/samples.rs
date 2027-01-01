//! Відліки звуку: гучність, перерахунок частоти, WAV для сервера.

pub(super) fn rms(samples: &[f32]) -> f32 {
    if samples.is_empty() {
        return 0.0;
    }
    (samples.iter().map(|s| s * s).sum::<f32>() / samples.len() as f32).sqrt()
}

/// До 16 кГц: кожен вихідний відлік — середнє свого відрізка входу (для мовлення цього досить).
pub(super) fn resample(input: &[f32], from: u32, to: u32) -> Vec<f32> {
    if from == to || input.is_empty() {
        return input.to_vec();
    }
    let step = from as f64 / to as f64;
    let count = (input.len() as f64 / step).floor() as usize;
    let mut out = Vec::with_capacity(count);
    for i in 0..count {
        let a = i as f64 * step;
        let b = a + step;
        if step >= 1.0 {
            let (lo, hi) = (a as usize, (b as usize).min(input.len()).max(a as usize + 1));
            out.push(input[lo..hi].iter().sum::<f32>() / (hi - lo) as f32);
        } else {
            let lo = a as usize;
            let hi = (lo + 1).min(input.len() - 1);
            let t = (a - lo as f64) as f32;
            out.push(input[lo] * (1.0 - t) + input[hi] * t);
        }
    }
    out
}

/// WAV: один канал, 16 біт.
pub(super) fn wav(samples: &[f32], rate: u32) -> Vec<u8> {
    let bytes = samples.len() as u32 * 2;
    let mut out = Vec::with_capacity(44 + bytes as usize);
    out.extend_from_slice(b"RIFF");
    out.extend_from_slice(&(36 + bytes).to_le_bytes());
    out.extend_from_slice(b"WAVEfmt ");
    out.extend_from_slice(&16u32.to_le_bytes());
    out.extend_from_slice(&1u16.to_le_bytes());
    out.extend_from_slice(&1u16.to_le_bytes());
    out.extend_from_slice(&rate.to_le_bytes());
    out.extend_from_slice(&(rate * 2).to_le_bytes());
    out.extend_from_slice(&2u16.to_le_bytes());
    out.extend_from_slice(&16u16.to_le_bytes());
    out.extend_from_slice(b"data");
    out.extend_from_slice(&bytes.to_le_bytes());
    for s in samples {
        out.extend_from_slice(&((s.clamp(-1.0, 1.0) * 32767.0) as i16).to_le_bytes());
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn resample_keeps_length_and_level() {
        let input: Vec<f32> = (0..48_000).map(|i| (i as f32 * 440.0 * std::f32::consts::TAU / 48_000.0).sin() * 0.5).collect();
        let out = resample(&input, 48_000, 16_000);
        assert_eq!(out.len(), 16_000);
        assert!((rms(&out) - rms(&input)).abs() < 0.02);
        assert_eq!(resample(&input, 16_000, 16_000).len(), input.len());
        assert_eq!(resample(&input[..8_000], 8_000, 16_000).len(), 16_000);
    }

    #[test]
    fn wav_header() {
        let raw = wav(&[0.0, 1.0, -1.0, 2.0], 16_000);
        assert_eq!(raw.len(), 44 + 8);
        assert_eq!(&raw[0..4], b"RIFF");
        assert_eq!(u32::from_le_bytes(raw[40..44].try_into().unwrap()), 8);
        assert_eq!(i16::from_le_bytes(raw[46..48].try_into().unwrap()), 32767);
        assert_eq!(i16::from_le_bytes(raw[50..52].try_into().unwrap()), 32767);
    }
}
