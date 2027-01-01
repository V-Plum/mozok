//! Голос на цьому комп'ютері (AH-196): гаряча клавіша, мікрофон, відтворення відповіді.
//! Розпізнає й відповідає сервер. Запис іде сторінці подією `voice`, а вже вона шле його серверу:
//! ключ пристрою живе в профілі сторінки, оболонка його не має. На диск запис не потрапляє.

use std::io::Cursor;
use std::num::NonZero;
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, AtomicU8, Ordering};
use std::sync::mpsc::{self, Receiver, RecvTimeoutError, Sender};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use base64::Engine;
use cpal::traits::{DeviceTrait, HostTrait, StreamTrait};
use serde::{Deserialize, Serialize};
use tauri::{AppHandle, Emitter, Manager, State};
use tauri_plugin_global_shortcut::{GlobalShortcutExt, ShortcutState};

/// Частота, якої чекають служби розпізнавання.
const RATE: u32 = 16_000;
/// Найдовша репліка; довше — запис закінчується сам.
const MAX_SECS: f32 = 30.0;
/// Коротше — випадковий дотик до клавіші, а не репліка.
const MIN_SECS: f32 = 0.35;
/// Тиша після мовлення, що означає «договорив» (режим без утримання).
const PAUSE_SECS: f32 = 1.3;
/// Скільки чекати першого слова (режим без утримання).
const WAIT_SECS: f32 = 6.0;

/// Мікрофон відкрився, але за цей час не дав жодного відліку — він «німий» (віртуальний, вимкнений драйвером).
const MUTE_SECS: f32 = 1.5;

const IDLE: u8 = 0;
const LISTENING: u8 = 1;
const SPEAKING: u8 = 2;

#[derive(Clone, Serialize, Deserialize, PartialEq, Debug)]
#[serde(default)]
pub struct Hotkey {
    pub enabled: bool,
    pub keys: String,
    /// `hold` — говорити, поки клавіші натиснуті; `toggle` — натиснути, сказати, пауза завершує.
    pub mode: String,
}

impl Default for Hotkey {
    fn default() -> Self {
        Hotkey { enabled: false, keys: "Control+Alt+Space".into(), mode: "hold".into() }
    }
}

#[derive(Clone, Serialize, Deserialize, PartialEq, Debug)]
#[serde(default)]
pub struct Wake {
    pub enabled: bool,
    pub phrase: String,
    /// 1 — лише чітко сказане, 5 — чує й здалеку (і частіше помиляється).
    pub sensitivity: u8,
}

impl Default for Wake {
    fn default() -> Self {
        Wake { enabled: false, phrase: "Hey Mozok".into(), sensitivity: 3 }
    }
}

#[derive(Clone, Serialize, Deserialize, PartialEq, Debug)]
#[serde(default)]
pub struct Settings {
    pub hotkey: Hotkey,
    pub wake: Wake,
    /// Назва мікрофона; порожньо — типовий у системі.
    pub mic: String,
    /// Короткі сигнали «слухаю» / «почув» / «не вийшло».
    pub sounds: bool,
}

impl Default for Settings {
    fn default() -> Self {
        Settings { hotkey: Hotkey::default(), wake: Wake::default(), mic: String::new(), sounds: true }
    }
}

impl Settings {
    fn file() -> std::path::PathBuf {
        crate::mode::home_dir().join("voice.json")
    }

    fn load() -> Settings {
        std::fs::read_to_string(Self::file())
            .ok()
            .and_then(|s| serde_json::from_str::<Settings>(&s).ok())
            .map(Settings::tidy)
            .unwrap_or_default()
    }

    fn tidy(mut self) -> Settings {
        if self.hotkey.mode != "toggle" {
            self.hotkey.mode = "hold".into();
        }
        self.hotkey.keys = self.hotkey.keys.trim().chars().take(60).collect();
        self.wake.phrase = self.wake.phrase.trim().chars().take(40).collect();
        self.wake.sensitivity = self.wake.sensitivity.clamp(1, 5);
        self.mic = self.mic.chars().take(200).collect();
        self
    }

    fn save(&self) -> Result<(), String> {
        let dir = crate::mode::home_dir();
        std::fs::create_dir_all(&dir).map_err(|e| e.to_string())?;
        let tmp = dir.join("voice.json.tmp");
        let text = serde_json::to_string_pretty(self).map_err(|e| e.to_string())?;
        std::fs::write(&tmp, text).map_err(|e| e.to_string())?;
        std::fs::rename(tmp, Self::file()).map_err(|e| e.to_string())
    }
}

/// Короткий журнал для діагностики: що відкрили, чим закінчилось. Самого звуку й слів тут немає.
fn note(line: &str) {
    use std::io::Write;
    let path = crate::mode::home_dir().join("voice.log");
    if std::fs::metadata(&path).is_ok_and(|m| m.len() > 200_000) {
        let _ = std::fs::rename(&path, path.with_extension("log.1"));
    }
    if let Ok(mut f) = std::fs::OpenOptions::new().create(true).append(true).open(&path) {
        let now = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map(|d| d.as_secs()).unwrap_or(0);
        let _ = writeln!(f, "{now} {line}");
    }
}

enum Cmd {
    /// `auto` — кінець репліки визначає пауза; без нього — відпущена клавіша.
    Start { auto: bool },
    Toggle,
    Stop,
    Cancel,
    Play(Vec<u8>),
    Hush,
    Cue(&'static str),
}

pub struct Voice {
    settings: Arc<Mutex<Settings>>,
    tx: Mutex<Sender<Cmd>>,
    phase: Arc<AtomicU8>,
    hotkey_error: Mutex<String>,
    /// Тека моделі слова-активатора; `None` — у цій збірці її немає.
    wake_dir: Option<PathBuf>,
    /// 1 — мікрофон для слова-активатора не дає звуку.
    wake_state: Arc<AtomicU8>,
}

impl Voice {
    pub fn start(app: AppHandle, wake_dir: Option<PathBuf>) -> Voice {
        let settings = Arc::new(Mutex::new(Settings::load()));
        let phase = Arc::new(AtomicU8::new(IDLE));
        let (tx, rx) = mpsc::channel();
        let wake_dir = wake_dir.filter(|d| crate::wake::available(d));
        if wake_dir.is_none() {
            eprintln!("voice: моделі слова-активатора поруч немає");
        }
        let wake_state = Arc::new(AtomicU8::new(0));
        let (s, p, w, ws) = (settings.clone(), phase.clone(), wake_dir.clone(), wake_state.clone());
        std::thread::Builder::new()
            .name("voice".into())
            .spawn(move || worker(app, rx, s, p, w, ws))
            .expect("voice thread");
        Voice { settings, tx: Mutex::new(tx), phase, hotkey_error: Mutex::new(String::new()), wake_dir, wake_state }
    }

    fn send(&self, cmd: Cmd) {
        if let Ok(tx) = self.tx.lock() {
            let _ = tx.send(cmd);
        }
    }

    fn current(&self) -> Settings {
        self.settings.lock().map(|s| s.clone()).unwrap_or_default()
    }
}

/// Натискання гарячої клавіші (спільний обробник додатка global-shortcut).
pub fn hotkey(app: &AppHandle, state: ShortcutState) {
    let Some(voice) = app.try_state::<Voice>() else { return };
    let hold = voice.current().hotkey.mode != "toggle";
    match (hold, state) {
        (true, ShortcutState::Pressed) => voice.send(Cmd::Start { auto: false }),
        (true, ShortcutState::Released) => voice.send(Cmd::Stop),
        (false, ShortcutState::Pressed) => voice.send(Cmd::Toggle),
        (false, ShortcutState::Released) => {}
    }
}

/// Реєструє клавіші з налаштувань; зайняті іншою програмою — причина лишається для вікна.
pub fn apply_hotkey(app: &AppHandle) {
    let Some(voice) = app.try_state::<Voice>() else { return };
    let set = voice.current();
    let shortcuts = app.global_shortcut();
    let _ = shortcuts.unregister_all();
    let mut error = String::new();
    if set.hotkey.enabled && !set.hotkey.keys.is_empty() {
        let deaf = crate::desktop::deaf();
        if !deaf.is_empty() {
            error = deaf.into();
        } else if let Err(e) = shortcuts.register(set.hotkey.keys.as_str()) {
            error = e.to_string();
            note(&format!("hotkey '{}' not registered: {error}", set.hotkey.keys));
        }
    }
    if let Ok(mut slot) = voice.hotkey_error.lock() {
        *slot = error;
    }
}

#[derive(Serialize)]
pub struct Info {
    settings: Settings,
    mics: Vec<String>,
    /// Типовий мікрофон системи; `None` — мікрофона немає.
    mic_default: Option<String>,
    hotkey_error: String,
    /// Чи вміє ця збірка слухати слово-активатор.
    wake_available: bool,
    /// Чому задана фраза не годиться: `short` — закоротка, `letters` — є знаки, яких модель не знає.
    wake_error: String,
    phase: &'static str,
}

fn mic_name(device: &cpal::Device) -> Option<String> {
    device.description().ok().map(|d| d.name().to_string())
}

fn info(voice: &Voice) -> Info {
    let host = cpal::default_host();
    let mut mics: Vec<String> = host
        .input_devices()
        .map(|list| list.filter_map(|d| mic_name(&d)).collect())
        .unwrap_or_default();
    mics.dedup();
    let settings = voice.current();
    let wake_error = match &voice.wake_dir {
        Some(dir) if settings.wake.enabled => match crate::wake::check(dir, &settings.wake.phrase) {
            Err(e) => e,
            Ok(()) if voice.wake_state.load(Ordering::Relaxed) == 1 => "no_signal".into(),
            Ok(()) => String::new(),
        },
        _ => String::new(),
    };
    Info {
        settings,
        mics,
        mic_default: host.default_input_device().and_then(|d| mic_name(&d)),
        hotkey_error: voice.hotkey_error.lock().map(|e| e.clone()).unwrap_or_default(),
        wake_available: voice.wake_dir.is_some(),
        wake_error,
        phase: match voice.phase.load(Ordering::Relaxed) {
            LISTENING => "listening",
            SPEAKING => "speaking",
            _ => "idle",
        },
    }
}

#[tauri::command]
pub async fn voice_info(voice: State<'_, Voice>) -> Result<Info, String> {
    Ok(info(&voice))
}

#[tauri::command]
pub async fn voice_set(app: AppHandle, voice: State<'_, Voice>, settings: Settings) -> Result<Info, String> {
    let settings = settings.tidy();
    settings.save()?;
    if let Ok(mut slot) = voice.settings.lock() {
        *slot = settings;
    }
    apply_hotkey(&app);
    Ok(info(&voice))
}

/// Кнопка у вікні: почати слухати (кінець — пауза) або закінчити. `send=false` — відкинути запис.
#[tauri::command]
pub fn voice_listen(voice: State<Voice>, on: bool, send: Option<bool>) {
    voice.send(match (on, send.unwrap_or(true)) {
        (true, _) => Cmd::Start { auto: true },
        (false, true) => Cmd::Stop,
        (false, false) => Cmd::Cancel,
    });
}

/// Відповідь сервера (mp3 або wav у base64) — у динаміки цього комп'ютера.
#[tauri::command]
pub fn voice_play(voice: State<Voice>, audio: String) -> Result<(), String> {
    let raw = base64::engine::general_purpose::STANDARD.decode(audio.as_bytes()).map_err(|e| e.to_string())?;
    if raw.len() > 24 * 1024 * 1024 {
        return Err("too long".into());
    }
    voice.send(Cmd::Play(raw));
    Ok(())
}

#[tauri::command]
pub fn voice_stop(voice: State<Voice>) {
    voice.send(Cmd::Hush);
}

/// Сигнал від сторінки: `error` — сервер не розібрав чи не відповів.
#[tauri::command]
pub fn voice_cue(voice: State<Voice>, kind: String) {
    voice.send(Cmd::Cue(match kind.as_str() {
        "start" => "start",
        "stop" => "stop",
        _ => "error",
    }));
}

// ───────────────────────── запис ─────────────────────────

struct Recording {
    stream: Option<cpal::Stream>,
    /// Що саме слухаємо — для журналу й підказки у вікні.
    device: String,
    started: Instant,
    buf: Arc<Mutex<Vec<f32>>>,
    rate: u32,
    auto: bool,
    scanned: usize,
    noise: f32,
    heard: bool,
    quiet: f32,
    /// Фон уже відомий (слухали до слова-активатора): перші 200 мс не міряємо.
    calibrated: bool,
    /// Запис почало слово-активатор, а не клавіша.
    woken: bool,
    failed: Arc<AtomicBool>,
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
    fn open(mic: &str, auto: bool) -> Result<Recording, String> {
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

    fn seconds(&self) -> f32 {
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
    fn mute(&self) -> bool {
        self.started.elapsed().as_secs_f32() >= MUTE_SECS && self.buf.lock().map(|b| b.is_empty()).unwrap_or(true)
    }

    /// Чим закінчити запис без команди: `Some(true)` — відправити, `Some(false)` — відкинути.
    /// Час рахуємо за годинником, а не за записаним: німий мікрофон інакше слухав би вічно.
    fn verdict(&mut self) -> Option<bool> {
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
    fn wake(&mut self, floor: f32) {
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

    fn take(self) -> (Vec<f32>, u32) {
        let rate = self.rate;
        let buf = self.buf.clone();
        drop(self);
        // Потік закривається осторонь і може ще дописати шматок — беремо те, що є зараз.
        let samples = buf.lock().map(|mut b| std::mem::take(&mut *b)).unwrap_or_default();
        (samples, rate)
    }
}

fn rms(samples: &[f32]) -> f32 {
    if samples.is_empty() {
        return 0.0;
    }
    (samples.iter().map(|s| s * s).sum::<f32>() / samples.len() as f32).sqrt()
}

/// До 16 кГц: кожен вихідний відлік — середнє свого відрізка входу (для мовлення цього досить).
pub fn resample(input: &[f32], from: u32, to: u32) -> Vec<f32> {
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
pub fn wav(samples: &[f32], rate: u32) -> Vec<u8> {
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

// ───────────────────────── слово-активатор ─────────────────────────

/// Постійне слухання: звук іде лише в модель на цьому комп'ютері й одразу забувається.
struct Ear {
    rec: Recording,
    fed: usize,
    floor: f32,
}

impl Ear {
    fn open(mic: &str) -> Result<Ear, String> {
        Ok(Ear { rec: Recording::open(mic, true)?, fed: 0, floor: 0.0 })
    }

    /// Віддає моделі нове (порціями по 10 мс, щоб перерахунок частоти не лишав швів). `true` — фразу почуто.
    fn listen(&mut self, detector: &mut crate::wake::Detector) -> bool {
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

// ───────────────────────── звук ─────────────────────────

struct Speaker {
    sink: Option<rodio::MixerDeviceSink>,
    player: Option<rodio::Player>,
    used: Instant,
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

    fn cue(&mut self, kind: &str) {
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

    fn play(&mut self, raw: Vec<u8>) -> Result<(), String> {
        self.hush();
        let source = rodio::Decoder::new(Cursor::new(raw)).map_err(|e| e.to_string())?;
        let mixer = self.mixer().ok_or("no_speaker")?;
        let player = rodio::Player::connect_new(mixer);
        player.append(source);
        self.player = Some(player);
        Ok(())
    }

    fn hush(&mut self) -> bool {
        match self.player.take() {
            Some(player) => {
                player.stop();
                true
            }
            None => false,
        }
    }

    /// Відповідь дограла?
    fn finished(&mut self) -> bool {
        if self.player.as_ref().is_some_and(|p| p.empty()) {
            self.player = None;
            self.used = Instant::now();
            return true;
        }
        false
    }

    /// Не тримати пристрій відкритим без потреби: він лишається «зайнятим» у мікшері Windows.
    fn rest(&mut self) {
        if self.player.is_none() && self.sink.is_some() && self.used.elapsed() > Duration::from_secs(2) {
            self.sink = None;
        }
    }
}

// ───────────────────────── потік голосу ─────────────────────────

#[derive(Serialize, Clone)]
struct Event {
    state: &'static str,
    #[serde(skip_serializing_if = "String::is_empty")]
    reason: String,
    #[serde(skip_serializing_if = "String::is_empty")]
    audio: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    ms: Option<u32>,
}

fn say(app: &AppHandle, state: &'static str, reason: &str) {
    let _ = app.emit("voice", Event { state, reason: reason.into(), audio: String::new(), ms: None });
}

fn worker(app: AppHandle, rx: Receiver<Cmd>, settings: Arc<Mutex<Settings>>, phase: Arc<AtomicU8>, wake_dir: Option<PathBuf>, wake_state: Arc<AtomicU8>) {
    let mut rec: Option<Recording> = None;
    let mut ear: Option<Ear> = None;
    let mut detector: Option<((String, u8), crate::wake::Detector)> = None;
    let mut ear_mic = String::new();
    let mut ear_tried: Option<Instant> = None;
    let mut speaker = Speaker { sink: None, player: None, used: Instant::now() };
    let read = || settings.lock().map(|s| s.clone()).unwrap_or_default();
    loop {
        let cmd = match rx.recv_timeout(Duration::from_millis(40)) {
            Ok(cmd) => Some(cmd),
            Err(RecvTimeoutError::Timeout) => None,
            Err(RecvTimeoutError::Disconnected) => return,
        };
        let mut end: Option<bool> = None;
        match cmd {
            Some(Cmd::Toggle) if rec.is_some() => end = Some(true),
            Some(Cmd::Start { .. }) if rec.is_some() => {}
            Some(Cmd::Start { .. }) | Some(Cmd::Toggle) => {
                // «Натиснув — сказав» (Toggle): кінець репліки визначає пауза.
                let auto = !matches!(cmd, Some(Cmd::Start { auto: false }));
                let set = read();
                // Натиснули під час відповіді — вона замовкає, слухаємо нове.
                speaker.hush();
                ear = None; // мікрофон один: постійне слухання поступається запису
                match Recording::open(&set.mic, auto) {
                    Ok(r) => {
                        if set.sounds {
                            speaker.cue("start");
                        }
                        rec = Some(r);
                        phase.store(LISTENING, Ordering::Relaxed);
                        say(&app, "listening", "");
                    }
                    Err(e) => {
                        note(&format!("open failed: {e}"));
                        if set.sounds {
                            speaker.cue("error");
                        }
                        phase.store(IDLE, Ordering::Relaxed);
                        say(&app, "idle", if e == "no_mic" { "no_mic" } else { "mic_failed" });
                    }
                }
            }
            Some(Cmd::Stop) => end = rec.as_ref().map(|_| true),
            Some(Cmd::Cancel) => end = rec.as_ref().map(|_| false),
            Some(Cmd::Play(raw)) => match speaker.play(raw) {
                Ok(()) => {
                    phase.store(SPEAKING, Ordering::Relaxed);
                    say(&app, "speaking", "");
                }
                Err(e) => {
                    phase.store(IDLE, Ordering::Relaxed);
                    say(&app, "idle", if e == "no_speaker" { "no_speaker" } else { "play_failed" });
                }
            },
            Some(Cmd::Hush) => {
                if speaker.hush() {
                    phase.store(IDLE, Ordering::Relaxed);
                    say(&app, "idle", "");
                }
            }
            Some(Cmd::Cue(kind)) => {
                if read().sounds {
                    speaker.cue(kind);
                }
            }
            _ => {}
        }
        if end.is_none() {
            end = rec.as_mut().and_then(|r| r.verdict());
        }
        if let (Some(send), Some(r)) = (end, rec.take()) {
            let heard = r.heard || !r.auto || r.woken; // після слова-активатора тиша — не помилка
            let (mute, device, wall) = (r.mute(), r.device.clone(), r.started.elapsed().as_secs_f32());
            let (samples, rate) = r.take();
            phase.store(IDLE, Ordering::Relaxed);
            let secs = samples.len() as f32 / rate.max(1) as f32;
            let sounds = read().sounds;
            note(&format!("end send={send} wall={wall:.1}s audio={secs:.1}s rms={:.4} mute={mute}", rms(&samples)));
            if mute || (samples.is_empty() && wall >= MIN_SECS) {
                // Пристрій є, а звуку не дає: назвемо його, щоб було видно, що обрати інший.
                if sounds {
                    speaker.cue("error");
                }
                let _ = app.emit("voice", Event { state: "idle", reason: "no_signal".into(), audio: device, ms: None });
            } else if !send {
                say(&app, "idle", if heard { "" } else { "silence" });
            } else if secs < MIN_SECS {
                say(&app, "idle", "short");
            } else if rms(&samples) < 0.002 {
                // Мікрофон вимкнено чи приглушено: слати серверу тишу немає сенсу.
                if sounds {
                    speaker.cue("error");
                }
                say(&app, "idle", "silence");
            } else {
                if sounds {
                    speaker.cue("stop");
                }
                let raw = wav(&resample(&samples, rate, RATE), RATE);
                let _ = app.emit(
                    "voice",
                    Event {
                        state: "heard",
                        reason: String::new(),
                        audio: base64::engine::general_purpose::STANDARD.encode(raw),
                        ms: Some((secs * 1000.0) as u32),
                    },
                );
            }
        }
        // Слово-активатор: слухаємо, коли ввімкнено й ніхто не говорить — ні людина, ні відповідь.
        let set = read();
        let want = wake_dir.is_some() && set.wake.enabled && rec.is_none() && phase.load(Ordering::Relaxed) != SPEAKING;
        if !want {
            ear = None;
        } else if let Some(dir) = &wake_dir {
            let key = (set.wake.phrase.clone(), set.wake.sensitivity);
            if detector.as_ref().is_some_and(|(k, _)| *k != key) {
                detector = None;
            }
            if ear.as_ref().is_some_and(|e| e.rec.mute()) {
                if let Some(e) = ear.take() {
                    note(&format!("wake: '{}' gives no sound", e.rec.device));
                    wake_state.store(1, Ordering::Relaxed);
                }
                ear_tried = Some(Instant::now() + Duration::from_secs(25)); // німий пристрій смикаємо раз на пів хвилини
            }
            if ear.as_ref().is_some_and(|e| e.rec.failed.load(Ordering::Relaxed)) || ear_mic != set.mic {
                ear = None;
                ear_mic = set.mic.clone();
                ear_tried = None;
            }
            // Мікрофона немає або фраза не годиться — пробуємо знову раз на п'ять секунд, без шуму.
            if (ear.is_none() || detector.is_none()) && ear_tried.is_none_or(|t| t.elapsed() > Duration::from_secs(5)) {
                ear_tried = Some(Instant::now());
                if detector.is_none() {
                    detector = crate::wake::Detector::new(dir, &key.0, key.1).ok().map(|d| (key, d));
                }
                if detector.is_some() && ear.is_none() {
                    ear = Ear::open(&set.mic).ok();
                }
            }
            if let (Some(e), Some((_, d))) = (ear.as_mut(), detector.as_mut()) {
                if e.fed > 0 {
                    wake_state.store(0, Ordering::Relaxed);
                }
                if e.listen(d) {
                    note("wake: phrase heard");
                    if let Some(mut e) = ear.take() {
                        e.rec.wake(e.floor);
                        if set.sounds {
                            speaker.cue("start");
                        }
                        rec = Some(e.rec);
                        phase.store(LISTENING, Ordering::Relaxed);
                        say(&app, "listening", "wake");
                    }
                }
            }
        }
        if speaker.finished() {
            phase.store(IDLE, Ordering::Relaxed);
            say(&app, "idle", "played");
        }
        speaker.rest();
    }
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

    #[test]
    fn settings_tidy() {
        let s: Settings = serde_json::from_str(r#"{"hotkey":{"mode":"weird","keys":"  F9 "},"wake":{"sensitivity":9}}"#).unwrap();
        let s = s.tidy();
        assert_eq!(s.hotkey.mode, "hold");
        assert_eq!(s.hotkey.keys, "F9");
        assert_eq!(s.wake.sensitivity, 5);
        assert!(s.sounds && !s.hotkey.enabled);
    }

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

    #[test]
    fn hotkey_strings_parse() {
        use std::str::FromStr;
        use tauri_plugin_global_shortcut::Shortcut;
        for keys in ["Control+Alt+Space", "Control+Shift+KeyM", "F9", "Alt+Backquote"] {
            assert!(Shortcut::from_str(keys).is_ok(), "{keys}");
        }
    }
}
