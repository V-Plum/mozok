//! Динаміки: короткі сигнали й відтворення відповіді.

use std::io::Cursor;
use std::num::NonZero;
use std::time::{Duration, Instant};

pub(super) struct Speaker {
    pub(super) sink: Option<rodio::MixerDeviceSink>,
    pub(super) player: Option<rodio::Player>,
    pub(super) used: Instant,
}

impl Speaker {
    fn mixer(&mut self) -> Option<&rodio::mixer::Mixer> {
        if self.sink.is_none() {
            let mut sink = rodio::DeviceSinkBuilder::open_default_sink().ok()?;
            sink.log_on_drop(false);
            self.sink = Some(sink);
        }
        self.used = Instant::now();
        self.sink.as_ref().map(|s| s.mixer())
    }

    pub(super) fn cue(&mut self, kind: &str) {
        let tones: &[(f32, f32)] = match kind {
            "start" => &[(660.0, 0.06), (880.0, 0.07)],
            "stop" => &[(880.0, 0.06), (660.0, 0.07)],
            _ => &[(233.0, 0.12), (196.0, 0.16)],
        };
        let rate = 44_100u32;
        let mut samples = Vec::new();
        for (freq, secs) in tones {
            let n = (rate as f32 * secs) as usize;
            for i in 0..n {
                // Плавний початок і кінець, щоб не клацало.
                let edge = (i.min(n - i) as f32 / (rate as f32 * 0.008)).min(1.0);
                samples.push((i as f32 * freq * std::f32::consts::TAU / rate as f32).sin() * 0.14 * edge);
            }
        }
        let (Some(one), Some(rate)) = (NonZero::new(1u16), NonZero::new(rate)) else { return };
        if let Some(mixer) = self.mixer() {
            mixer.add(rodio::buffer::SamplesBuffer::new(one, rate, samples));
        }
    }

    pub(super) fn play(&mut self, raw: Vec<u8>) -> Result<(), String> {
        self.hush();
        let source = rodio::Decoder::new(Cursor::new(raw)).map_err(|e| e.to_string())?;
        let mixer = self.mixer().ok_or("no_speaker")?;
        let player = rodio::Player::connect_new(mixer);
        player.append(source);
        self.player = Some(player);
        Ok(())
    }

    pub(super) fn hush(&mut self) -> bool {
        match self.player.take() {
            Some(player) => {
                player.stop();
                true
            }
            None => false,
        }
    }

    /// Відповідь дограла?
    pub(super) fn finished(&mut self) -> bool {
        if self.player.as_ref().is_some_and(|p| p.empty()) {
            self.player = None;
            self.used = Instant::now();
            return true;
        }
        false
    }

    /// Не тримати пристрій відкритим без потреби: він лишається «зайнятим» у мікшері Windows.
    pub(super) fn rest(&mut self) {
        if self.player.is_none() && self.sink.is_some() && self.used.elapsed() > Duration::from_secs(2) {
            self.sink = None;
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use super::super::record::{mic_name, Recording};
    use cpal::traits::HostTrait;

    /// Справжня відповідь Home Assistant (mp3), якщо її поклали поруч: MOZOK_TEST_MP3=шлях.
    #[test]
    fn decodes_server_reply() {
        let Ok(path) = std::env::var("MOZOK_TEST_MP3") else { return };
        let raw = std::fs::read(path).unwrap();
        let source = rodio::Decoder::new(Cursor::new(raw)).unwrap();
        assert!(source.count() > 8_000);
    }

    /// Живий звук цього комп'ютера: сигнал, пауза, закриття пристрою — і все це не має зависати. MOZOK_TEST_AUDIO=1.
    #[test]
    fn speaker_does_not_hang() {
        if std::env::var("MOZOK_TEST_AUDIO").is_err() { return }
        let t = Instant::now();
        let mut sp = Speaker { sink: None, player: None, used: Instant::now() };
        sp.cue("start");
        eprintln!("cue {:?} sink={}", t.elapsed(), sp.sink.is_some());
        std::thread::sleep(Duration::from_millis(2300));
        sp.rest();
        eprintln!("rest {:?} sink={}", t.elapsed(), sp.sink.is_some());
        let host = cpal::default_host();
        eprintln!("mic {:?}", host.default_input_device().and_then(|d| mic_name(&d)));
        match Recording::open("", true) {
            Ok(mut r) => { std::thread::sleep(Duration::from_millis(600)); eprintln!("rec {:.2}s {:?}", r.seconds(), r.verdict()); let _ = r.take(); eprintln!("dropped {:?}", t.elapsed()); }
            Err(e) => eprintln!("rec err {e}"),
        }
    }
}
