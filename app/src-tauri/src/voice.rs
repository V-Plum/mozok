//! Голос на цьому комп'ютері (AH-196): гаряча клавіша, мікрофон, відтворення відповіді.
//! Розпізнає й відповідає сервер. Запис іде сторінці подією `voice`, а вже вона шле його серверу:
//! ключ пристрою живе в профілі сторінки, оболонка його не має. На диск запис не потрапляє.

use std::path::PathBuf;
use std::sync::atomic::{AtomicU8, Ordering};
use std::sync::mpsc::{self, Sender};
use std::sync::{Arc, Mutex};

use base64::Engine;
use cpal::traits::HostTrait;
use serde::Serialize;
use tauri::{AppHandle, Manager, State};
use tauri_plugin_global_shortcut::{GlobalShortcutExt, ShortcutState};

mod record;
mod samples;
mod settings;
mod speaker;
mod worker;

use record::mic_name;
use settings::Settings;

/// Частота, якої чекають служби розпізнавання.
const RATE: u32 = 16_000;

const IDLE: u8 = 0;
const LISTENING: u8 = 1;
const SPEAKING: u8 = 2;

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
        let wake_state = Arc::new(AtomicU8::new(0));
        let (s, p, w, ws) = (settings.clone(), phase.clone(), wake_dir.clone(), wake_state.clone());
        std::thread::Builder::new()
            .name("voice".into())
            .spawn(move || worker::worker(app, rx, s, p, w, ws))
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
        if let Err(e) = crate::desktop::hear(app, &set.hotkey.keys) {
            error = e;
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

#[cfg(test)]
mod tests {
    #[test]
    fn hotkey_strings_parse() {
        use std::str::FromStr;
        use tauri_plugin_global_shortcut::Shortcut;
        for keys in ["Control+Alt+Space", "Control+Shift+KeyM", "F9", "Alt+Backquote"] {
            assert!(Shortcut::from_str(keys).is_ok(), "{keys}");
        }
    }
}
