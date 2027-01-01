//! Мікрофон: запис репліки до паузи й постійне слухання слова-активатора.

use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::Instant;

use cpal::traits::{DeviceTrait, HostTrait, StreamTrait};

use super::samples::{resample, rms};
use super::{note, RATE};

/// Найдовша репліка; довше — запис закінчується сам.
const MAX_SECS: f32 = 30.0;
/// Тиша після мовлення, що означає «договорив» (режим без утримання).
const PAUSE_SECS: f32 = 1.3;
/// Скільки чекати першого слова (режим без утримання).
const WAIT_SECS: f32 = 6.0;
/// Мікрофон відкрився, але за цей час не дав жодного відліку — він «німий» (віртуальний, вимкнений драйвером).
const MUTE_SECS: f32 = 1.5;

pub(super) fn mic_name(device: &cpal::Device) -> Option<String> {
    device.description().ok().map(|d| d.name().to_string())
}

pub(super) struct Recording {
    stream: Option<cpal::Stream>,
    /// Що саме слухаємо — для журналу й підказки у вікні.
    pub(super) device: String,
    pub(super) started: Instant,
    buf: Arc<Mutex<Vec<f32>>>,
    rate: u32,
    pub(super) auto: bool,
    scanned: usize,
    noise: f32,
    pub(super) heard: bool,
    quiet: f32,
    /// Фон уже відомий (слухали до слова-активатора): перші 200 мс не міряємо.
    calibrated: bool,
    /// Запис почало слово-активатор, а не клавіша.
    pub(super) woken: bool,
    pub(super) failed: Arc<AtomicBool>,
    /// Відколи чекаємо першого слова.
    since: Instant,
}

/// Потік закриваємо осторонь: драйвер, що завис, не має тримати весь голос (і кнопку «Готово»).
impl Drop for Recording {
    fn drop(&mut self) {
        if let Some(stream) = self.stream.take() {
            let _ = std::thread::Builder::new().name("voice-close".into()).spawn(move || drop(stream));
        }
    }
}

fn push<T>(data: &[T], channels: usize, buf: &Mutex<Vec<f32>>)
where
    T: cpal::Sample,
    f32: cpal::FromSample<T>,
{
    use cpal::FromSample;
    let Ok(mut out) = buf.lock() else { return };
    for frame in data.chunks(channels.max(1)) {
        let sum: f32 = frame.iter().map(|s| f32::from_sample_(*s)).sum();
        out.push(sum / frame.len() as f32);
    }
}

impl Recording {
    pub(super) fn open(mic: &str, auto: bool) -> Result<Recording, String> {
        let host = cpal::default_host();
        let named = if mic.is_empty() {
            None
        } else {
            host.input_devices().ok().and_then(|mut list| list.find(|d| mic_name(d).as_deref() == Some(mic)))
        };
        let device = named.or_else(|| host.default_input_device()).ok_or("no_mic")?;
        let config = device.default_input_config().map_err(|e| e.to_string())?;
        let (rate, channels) = (config.sample_rate(), config.channels() as usize);
        let name = mic_name(&device).unwrap_or_default();
        let format = config.sample_format();
        let buf = Arc::new(Mutex::new(Vec::<f32>::with_capacity(rate as usize * 8)));
        let failed = Arc::new(AtomicBool::new(false));
        let flag = failed.clone();
        // Мікрофон висмикнули чи змінився пристрій: постійне слухання відкриє його заново.
        let fail = move |e: cpal::Error| {
            if !matches!(e.kind(), cpal::ErrorKind::Xrun | cpal::ErrorKind::RealtimeDenied) {
                flag.store(true, Ordering::Relaxed);
            }
        };
        let b = buf.clone();
        let stream = match config.sample_format() {
            cpal::SampleFormat::F32 => {
                device.build_input_stream(config.into(), move |d: &[f32], _: &_| push(d, channels, &b), fail.clone(), None)
            }
            cpal::SampleFormat::I16 => {
                device.build_input_stream(config.into(), move |d: &[i16], _: &_| push(d, channels, &b), fail.clone(), None)
            }
            cpal::SampleFormat::U16 => {
                device.build_input_stream(config.into(), move |d: &[u16], _: &_| push(d, channels, &b), fail.clone(), None)
            }
            cpal::SampleFormat::I32 => {
                device.build_input_stream(config.into(), move |d: &[i32], _: &_| push(d, channels, &b), fail, None)
            }
            other => return Err(format!("sample format {other}")),
        }
        .map_err(|e| e.to_string())?;
        stream.play().map_err(|e| e.to_string())?;
        note(&format!("open '{name}' {rate} Hz {channels} ch {format}"));
        Ok(Recording { stream: Some(stream), device: name, started: Instant::now(), buf, rate, auto, scanned: 0, noise: 0.0, heard: false, quiet: 0.0, calibrated: false, woken: false, failed, since: Instant::now() })
    }

    pub(super) fn seconds(&self) -> f32 {
        self.buf.lock().map(|b| b.len()).unwrap_or(0) as f32 / self.rate as f32
    }

    /// Дивиться нові шматки по 30 мс: чи вже говорили і скільки триває тиша.
    fn scan(&mut self) {
        let frame = (self.rate as usize * 30 / 1000).max(1);
        let Ok(buf) = self.buf.lock() else { return };
        while self.scanned + frame <= buf.len() {
            let level = rms(&buf[self.scanned..self.scanned + frame]);
            let at = self.scanned as f32 / self.rate as f32;
            self.scanned += frame;
            if !self.calibrated && at < 0.2 {
                // Перші 200 мс — фон кімнати (і сигнал «слухаю» з динаміків).
                self.noise = self.noise.max(level);
                continue;
            }
            let gate = (self.noise * 2.5).clamp(0.012, 0.05);
            if level > gate {
                self.heard = true;
                self.quiet = 0.0;
            } else {
                self.quiet += 0.03;
            }
        }
    }

    /// Мікрофон відкрито, а звуку від нього немає зовсім.
    pub(super) fn mute(&self) -> bool {
        self.started.elapsed().as_secs_f32() >= MUTE_SECS && self.buf.lock().map(|b| b.is_empty()).unwrap_or(true)
    }

    /// Чим закінчити запис без команди: `Some(true)` — відправити, `Some(false)` — відкинути.
    /// Час рахуємо за годинником, а не за записаним: німий мікрофон інакше слухав би вічно.
    pub(super) fn verdict(&mut self) -> Option<bool> {
        if self.mute() {
            return Some(false);
        }
        // Після слова-активатора в записі вже є півтори секунди до нього.
        let wall = self.started.elapsed().as_secs_f32();
        if self.seconds() >= MAX_SECS || (!self.woken && wall >= MAX_SECS + 2.0) {
            return Some(true);
        }
        if !self.auto {
            return None;
        }
        self.scan();
        if self.heard && self.quiet >= PAUSE_SECS {
            return Some(true);
        }
        if !self.heard && self.since.elapsed().as_secs_f32() >= WAIT_SECS {
            return Some(false);
        }
        None
    }

    /// Слово-активатор прозвучало: той самий потік стає записом звернення. Лишаємо останні 1,5 с —
    /// саму фразу, щоб початок прохання, сказаного без паузи, не обрізався.
    pub(super) fn wake(&mut self, floor: f32) {
        let keep = self.rate as usize * 3 / 2;
        let mut len = 0;
        if let Ok(mut buf) = self.buf.lock() {
            let cut = buf.len().saturating_sub(keep);
            buf.drain(..cut);
            len = buf.len();
        }
        // Мовлення шукаємо вже після фрази й сигналу «слухаю» (чверть секунди на нього).
        self.scanned = len + self.rate as usize / 4;
        (self.auto, self.calibrated, self.woken) = (true, true, true);
        (self.noise, self.heard, self.quiet) = (floor, false, 0.0);
        self.since = Instant::now();
    }

    pub(super) fn take(self) -> (Vec<f32>, u32) {
        let rate = self.rate;
        let buf = self.buf.clone();
        drop(self);
        // Потік закривається осторонь і може ще дописати шматок — беремо те, що є зараз.
        let samples = buf.lock().map(|mut b| std::mem::take(&mut *b)).unwrap_or_default();
        (samples, rate)
    }
}

/// Постійне слухання: звук іде лише в модель на цьому комп'ютері й одразу забувається.
pub(super) struct Ear {
    pub(super) rec: Recording,
    pub(super) fed: usize,
    pub(super) floor: f32,
}

impl Ear {
    pub(super) fn open(mic: &str) -> Result<Ear, String> {
        Ok(Ear { rec: Recording::open(mic, true)?, fed: 0, floor: 0.0 })
    }

    /// Віддає моделі нове (порціями по 10 мс, щоб перерахунок частоти не лишав швів). `true` — фразу почуто.
    pub(super) fn listen(&mut self, detector: &mut crate::wake::Detector) -> bool {
        let rate = self.rec.rate as usize;
        let block = (rate / 100).max(1);
        let chunk = {
            let Ok(mut buf) = self.rec.buf.lock() else { return false };
            let n = (buf.len() - self.fed) / block * block;
            if n == 0 {
                return false;
            }
            let chunk = resample(&buf[self.fed..self.fed + n], self.rec.rate, RATE);
            self.fed += n;
            // Пам'ятаємо лише останні секунди: решта нікому не потрібна.
            if buf.len() > rate * 6 {
                let cut = buf.len() - rate * 2;
                buf.drain(..cut);
                self.fed -= cut.min(self.fed);
            }
            chunk
        };
        // Фон кімнати: швидко вниз, повільно вгору.
        let level = rms(&chunk);
        self.floor = if self.floor == 0.0 || level < self.floor { level } else { self.floor + (level - self.floor) * 0.01 };
        detector.feed(&chunk)
    }
}
