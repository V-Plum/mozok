//! Служба Mozok на цьому ж комп'ютері (AH-322, лише Linux): встановити її з вікна й стати її власником.
//!
//! Обидві дії виконує root: вікно запускає через pkexec малого помічника, система сама питає пароль адміністратора.
//! Розмова — рядками JSON (packaging/linux/setup/{talk,window}.py). Сторінка бачить усе, крім посилання власника:
//! його оболонка забирає собі, звіряє сертифікат служби з названим у тій самій розмові й відкриває сторінку служби.

use std::io::{BufRead, BufReader, Read, Write};
use std::process::{ChildStdin, Command, Stdio};
use std::sync::Mutex;

use serde::Serialize;
use serde_json::{Value, json};
use tauri::{AppHandle, Emitter, Manager, State};

const PARTS: &str = "/usr/lib/mozok-desktop";
const RELEASE: &str = "/opt/mozok/current/release.json";

#[derive(Serialize)]
pub struct HereInfo {
    /// Версія встановленої служби; порожньо — її немає.
    service: String,
    /// Чи вміє це вікно встановити її: архів служби приходить разом із пакетом.
    package: bool,
}

/// None — на цій системі служби немає взагалі: дім веде сам застосунок.
pub fn info() -> Option<HereInfo> {
    cfg!(target_os = "linux").then(|| HereInfo {
        service: std::fs::read_to_string(RELEASE).map(|t| version(&t)).unwrap_or_default(),
        package: std::path::Path::new(PARTS).join("install").is_file(),
    })
}

fn version(release: &str) -> String {
    serde_json::from_str::<Value>(release).ok().and_then(|v| v["version"].as_str().map(str::to_string)).unwrap_or_default()
}

/// Розмова з помічником; одночасно лише одна. Закрити stdin — сказати йому, що вікно передумало.
#[derive(Default)]
pub struct Here(Mutex<Talk>);

#[derive(Default)]
struct Talk {
    busy: bool,
    to: Option<ChildStdin>,
}

/// Рядок помічника: посилання власника — оболонці, решта — сторінці.
enum Line {
    Link { url: String, secret: String, ca: String },
    Page(Value),
}

fn read(line: &str) -> Option<Line> {
    let v: Value = serde_json::from_str(line).ok()?;
    let text = |k: &str| v[k].as_str().map(str::to_string);
    match (text("url"), text("secret"), text("ca")) {
        (Some(url), Some(secret), Some(ca)) => Some(Line::Link { url, secret, ca }),
        _ if v.get("secret").is_some() || !v.is_object() => None,
        _ => Some(Line::Page(v)),
    }
}

/// talk — номер розмови, який дала сторінка: кінець попередньої не має потрапити в нову.
fn tell(app: &AppHandle, talk: u64, mut what: Value) {
    what["talk"] = talk.into();
    let _ = app.emit_to("main", "here", what);
}

/// Запустити помічника: встановити службу й увійти або лише увійти. Далі сторінка слухає подію `here`.
#[tauri::command]
pub fn here_start(app: AppHandle, here: State<Here>, install: bool, uk: bool, talk: u64) -> Result<(), String> {
    if info().is_none() {
        return Err("system".into());
    }
    let mut now = here.0.lock().unwrap();
    if now.busy {
        return Err("busy".into());
    }
    let mut cmd = Command::new("/usr/bin/pkexec");
    cmd.arg(format!("{PARTS}/{}", if install { "install" } else { "owner" })).args(uk.then_some("--uk"));
    let mut child = cmd.stdin(Stdio::piped()).stdout(Stdio::piped()).stderr(Stdio::piped()).spawn().map_err(|e| format!("pkexec: {e}"))?;
    *now = Talk { busy: true, to: child.stdin.take() };
    drop(now);
    let (out, mut err) = (child.stdout.take(), child.stderr.take());
    std::thread::spawn(move || {
        let why = std::thread::spawn(move || {
            let mut text = Vec::new();
            if let Some(e) = err.as_mut() {
                let _ = e.read_to_end(&mut text);
            }
            let text = String::from_utf8_lossy(&text).trim().to_string();
            text.chars().skip(text.chars().count().saturating_sub(600)).collect::<String>()
        });
        for line in out.into_iter().flat_map(|o| BufReader::new(o).lines()).map_while(Result::ok) {
            match read(&line) {
                Some(Line::Page(v)) => tell(&app, talk, v),
                Some(Line::Link { url, secret, ca }) => {
                    if let Err(e) = crate::mode::enter(&app, &url, &ca, &secret) {
                        tell(&app, talk, json!({ "refused": e }));
                        hush(&app);
                    }
                }
                None => {}
            }
        }
        let code = child.wait().ok().and_then(|s| s.code()).unwrap_or(-1);
        // Спершу сказати, потім звільнити місце: інакше нова розмова прийняла б цей кінець за свій.
        tell(&app, talk, json!({ "exit": code, "why": why.join().unwrap_or_default() }));
        *app.state::<Here>().0.lock().unwrap() = Talk::default();
    });
    Ok(())
}

/// Відповідь помічникові: PIN власника або ключ відновлення.
#[tauri::command]
pub fn here_say(here: State<Here>, pin: Option<String>, key: Option<String>) -> Result<(), String> {
    let line = match key {
        Some(key) => json!({ "key": key }),
        None => json!({ "pin": pin }),
    };
    let mut talk = here.0.lock().unwrap();
    let to = talk.to.as_mut().ok_or("gone")?;
    to.write_all(format!("{line}\n").as_bytes()).and_then(|_| to.flush()).map_err(|_| "gone".to_string())
}

#[tauri::command]
pub fn here_stop(app: AppHandle) {
    hush(&app);
}

fn hush(app: &AppHandle) {
    app.state::<Here>().0.lock().unwrap().to = None;
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_link_never_reaches_the_page() {
        assert!(matches!(read(r#"{"url":"https://127.0.0.1:8788/","secret":"s","ca":"AA"}"#), Some(Line::Link { .. })));
        assert!(read(r#"{"secret":"s"}"#).is_none());
        assert!(read(r#"["secret"]"#).is_none());
        assert!(read("Error executing command").is_none());
        assert!(matches!(read(r#"{"pin":true}"#), Some(Line::Page(v)) if v["pin"] == true));
    }

    #[test]
    fn the_version_of_the_service() {
        assert_eq!(version(r#"{"version":"1.2.3","format":1}"#), "1.2.3");
        assert_eq!(version("broken"), "");
    }
}
