//! Потік голосу: команди, запис, слово-активатор і відповідь по черзі; про все каже сторінці подією `voice`.

use std::path::PathBuf;
use std::sync::atomic::{AtomicU8, Ordering};
use std::sync::mpsc::{Receiver, RecvTimeoutError};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use base64::Engine;
use serde::Serialize;
use tauri::{AppHandle, Emitter};

use super::record::{Ear, Recording};
use super::samples::{resample, rms, wav};
use super::settings::Settings;
use super::speaker::Speaker;
use super::{note, Cmd, IDLE, LISTENING, RATE, SPEAKING};

/// Коротше — випадковий дотик до клавіші, а не репліка.
const MIN_SECS: f32 = 0.35;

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

pub(super) fn worker(app: AppHandle, rx: Receiver<Cmd>, settings: Arc<Mutex<Settings>>, phase: Arc<AtomicU8>, wake_dir: Option<PathBuf>, wake_state: Arc<AtomicU8>) {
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
