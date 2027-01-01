//! Налаштування голосу: гаряча клавіша, слово-активатор, мікрофон, сигнали. Файл `voice.json` у теці програми.

use serde::{Deserialize, Serialize};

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

    pub(super) fn load() -> Settings {
        std::fs::read_to_string(Self::file())
            .ok()
            .and_then(|s| serde_json::from_str::<Settings>(&s).ok())
            .map(Settings::tidy)
            .unwrap_or_default()
    }

    pub(super) fn tidy(mut self) -> Settings {
        if self.hotkey.mode != "toggle" {
            self.hotkey.mode = "hold".into();
        }
        self.hotkey.keys = self.hotkey.keys.trim().chars().take(60).collect();
        self.wake.phrase = self.wake.phrase.trim().chars().take(40).collect();
        self.wake.sensitivity = self.wake.sensitivity.clamp(1, 5);
        self.mic = self.mic.chars().take(200).collect();
        self
    }

    pub(super) fn save(&self) -> Result<(), String> {
        let dir = crate::mode::home_dir();
        std::fs::create_dir_all(&dir).map_err(|e| e.to_string())?;
        let tmp = dir.join("voice.json.tmp");
        let text = serde_json::to_string_pretty(self).map_err(|e| e.to_string())?;
        std::fs::write(&tmp, text).map_err(|e| e.to_string())?;
        std::fs::rename(tmp, Self::file()).map_err(|e| e.to_string())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn settings_tidy() {
        let s: Settings = serde_json::from_str(r#"{"hotkey":{"mode":"weird","keys":"  F9 "},"wake":{"sensitivity":9}}"#).unwrap();
        let s = s.tidy();
        assert_eq!(s.hotkey.mode, "hold");
        assert_eq!(s.hotkey.keys, "F9");
        assert_eq!(s.wake.sensitivity, 5);
        assert!(s.sounds && !s.hotkey.enabled);
    }
}
