//! Повернення до попередньої версії, коли після оновлення ядро не запускається (AH-280).
//!
//! Перед встановленням оновлення вікно каже оболонці, на яку версію йде (`update_begin`): у теці стану лишається
//! запис «з якої на яку». Щойно ядро нової версії відпрацювало час на запуск і відповіло, запис позначається
//! вдалим. Якщо ж воно кілька разів поспіль упало одразу після запуску (або його файлів немає), вікно пропонує
//! кнопку «Повернути версію N»: оболонка тим самим оновлювачем, з тією самою перевіркою підпису, ставить
//! інсталятор попередньої версії з її випуску. Версію, що не запустилась, після цього не пропонуємо знову,
//! доки користувач сам не попросить: інакше автооновлення поставило б її вдруге.
//!
//! Нічого не робиться само: повернення — рішення людини. Дані, які нова версія встигла змінити, лишаються як є.

use std::path::{Path, PathBuf};

use serde::{Deserialize, Serialize};
use tauri::{AppHandle, Manager};

use crate::supervisor::Supervisor;

/// Звідки береться маніфест оновлювача для конкретної версії.
const RELEASE: &str = "https://github.com/V-Plum/mozok/releases/download";

#[derive(Serialize, Deserialize, Default, Clone, Debug, PartialEq)]
pub struct Marker {
    /// Версія, з якої оновлювались (до неї можна повернутись).
    #[serde(default)]
    pub from: String,
    /// Версія, на яку оновлювались.
    #[serde(default)]
    pub to: String,
    #[serde(default)]
    pub at: u64,
    /// Ядро версії `to` запустилось і відповіло.
    #[serde(default)]
    pub ok: bool,
    /// Запис зроблено поверненням: `from` — версія, що не запустилась. Назад на неї не пропонуємо.
    #[serde(default)]
    pub rolled: bool,
    /// Версія, яку не пропонуємо, бо після неї ядро не запускалось.
    #[serde(default)]
    pub skip: String,
    /// Ядро ще не записало в журнал, що версію повернуто.
    #[serde(default)]
    pub tell: bool,
}

pub fn path(data: &Path) -> PathBuf {
    data.join("state").join("shell_update.json")
}

pub fn read(data: &Path) -> Marker {
    std::fs::read_to_string(path(data)).ok().and_then(|s| serde_json::from_str(&s).ok()).unwrap_or_default()
}

fn write(data: &Path, m: &Marker) -> bool {
    let p = path(data);
    if let Some(dir) = p.parent() {
        let _ = std::fs::create_dir_all(dir);
    }
    let tmp = p.with_extension("shell.tmp"); // ядро пише той самий файл через власний тимчасовий
    serde_json::to_string(m).ok().map(|s| std::fs::write(&tmp, s).is_ok() && std::fs::rename(&tmp, &p).is_ok()).unwrap_or(false)
}

/// Версія виду 1.2.3 (без шляхів і зайвого): із неї складається адреса випуску.
pub fn plain_version(v: &str) -> bool {
    let parts: Vec<&str> = v.split('.').collect();
    parts.len() == 3 && parts.iter().all(|p| !p.is_empty() && p.len() <= 6 && p.chars().all(|c| c.is_ascii_digit()))
}

fn key(v: &str) -> Option<(u32, u32, u32)> {
    if !plain_version(v) {
        return None;
    }
    let mut p = v.split('.').filter_map(|x| x.parse::<u32>().ok());
    Some((p.next()?, p.next()?, p.next()?))
}

/// Чи `a` справді старша версія за `b`. Незрозуміла версія — ні.
pub fn older(a: &str, b: &str) -> bool {
    matches!((key(a), key(b)), (Some(x), Some(y)) if x < y)
}

/// Запис перед оновленням. Пропущена версія лишається пропущеною, якщо ставлять не її.
pub fn begun(old: &Marker, current: &str, to: &str, at: u64) -> Marker {
    Marker {
        from: current.into(),
        to: to.into(),
        at,
        ok: false,
        rolled: false,
        skip: if old.skip == to { String::new() } else { old.skip.clone() },
        tell: false,
    }
}

/// До якої версії пропонувати повернутись — або нічого. Пропонуємо, лише коли: ядро з інсталятора (власна тека
/// ядра від версії застосунку не залежить), воно не запускається, на цю версію справді щойно оновлювались, ядро
/// відтоді жодного разу не запрацювало, і це не наслідок попереднього повернення. Повертаємось лише на старшу
/// версію: запис у теці стану не має змусити поставити щось новіше чи незрозуміле.
/// Окремий випадок — повернення, що не відбулось (інсталятор стартував, але нічого не встановив): запис уже каже
/// «повернуто», а працює досі несправна версія. Тоді пропонуємо те саме повернення ще раз.
pub fn offer(m: &Marker, current: &str, problem: &str, bundled: bool) -> Option<String> {
    let stuck = problem == "crash" || problem == "launch";
    if !(bundled && stuck) || m.ok {
        return None;
    }
    if m.rolled {
        return (m.from == current && older(&m.to, current)).then(|| m.to.clone());
    }
    (m.to == current && older(&m.from, current)).then(|| m.from.clone())
}

/// Ядро відпрацювало час на запуск і відповіло: оновлення (чи повернення) вдалось.
/// false — запис не вдалося зберегти: спробувати ще раз пізніше.
pub fn confirm(data: &Path, current: &str) -> bool {
    let mut m = read(data);
    if !m.ok && m.to == current {
        m.ok = true;
        return write(data, &m);
    }
    // Повернення не встановилось, а ядро цієї версії таки запрацювало: причина була тимчасова, запис закрито —
    // інакше падіння через тижні знову показало б кнопку повернення.
    if !m.ok && m.rolled && m.from == current {
        m.ok = true;
        m.tell = false;
        return write(data, &m);
    }
    true
}

fn manifest(version: &str) -> String {
    format!("{RELEASE}/v{version}/latest.json")
}

#[tauri::command]
pub fn update_begin(app: AppHandle, to: String) {
    let sup = app.state::<Supervisor>();
    if !plain_version(&to) {
        return;
    }
    let current = app.package_info().version.to_string();
    let data = sup.data_dir();
    write(&data, &begun(&read(&data), &current, &to, crate::supervisor::now()));
}

/// Версія, яку зараз не пропонуємо (після неї ядро не запускалось), або порожньо.
#[tauri::command]
pub fn update_skipped(app: AppHandle) -> String {
    read(&app.state::<Supervisor>().data_dir()).skip
}

/// Користувач сам попросив спробувати пропущену версію ще раз.
#[tauri::command]
pub fn update_unskip(app: AppHandle) {
    let data = app.state::<Supervisor>().data_dir();
    let mut m = read(&data);
    if !m.skip.is_empty() {
        m.skip.clear();
        write(&data, &m);
    }
}

/// Поставити попередню версію: той самий оновлювач і та сама перевірка підпису, лише маніфест — з її випуску.
#[tauri::command]
pub async fn rollback(app: AppHandle) -> Result<(), String> {
    use tauri_plugin_updater::UpdaterExt;
    let (data, problem, bundled) = {
        let sup = app.state::<Supervisor>();
        (sup.data_dir(), sup.problem(), sup.bundled())
    };
    let current = app.package_info().version.to_string();
    let old = read(&data);
    let Some(back) = offer(&old, &current, problem, bundled) else {
        return Err("no_rollback".into());
    };
    let url = tauri::Url::parse(&manifest(&back)).map_err(|e| e.to_string())?;
    let want = back.clone();
    let updater = app
        .updater_builder()
        .endpoints(vec![url])
        .map_err(|e| e.to_string())?
        // Звичайний оновлювач бере лише новішу версію; тут потрібна рівно попередня.
        .version_comparator(move |_current, remote| remote.version.to_string() == want)
        .build()
        .map_err(|e| e.to_string())?;
    // Тексти помилок оновлювача — англійські й технічні: вікну віддаємо лише код, подробиці — в журнал оболонки.
    let update = updater.check().await.map_err(|e| { eprintln!("rollback: check: {e}"); "no_network".to_string() })?.ok_or("no_release")?;
    let bytes = update.download(|_, _| {}, || {}).await.map_err(|e| { eprintln!("rollback: download: {e}"); "no_download".to_string() })?;
    // Запис — перед встановленням: інсталятор закриває застосунок, і після нього вже нічого не виконається.
    let after = Marker { from: current.clone(), to: back, at: crate::supervisor::now(), ok: false, rolled: true, skip: current, tell: true };
    if !write(&data, &after) {
        return Err("state_write".into());
    }
    if let Err(e) = update.install(bytes) {
        write(&data, &old);
        eprintln!("rollback: install: {e}");
        return Err("no_install".into());
    }
    app.restart();
}

#[cfg(test)]
mod tests {
    use super::*;

    fn m(from: &str, to: &str) -> Marker {
        Marker { from: from.into(), to: to.into(), ..Default::default() }
    }

    #[test]
    fn when_to_offer() {
        let fresh = m("0.2.0", "0.2.1");
        assert_eq!(offer(&fresh, "0.2.1", "crash", true), Some("0.2.0".into()));
        assert_eq!(offer(&fresh, "0.2.1", "launch", true), Some("0.2.0".into()));
        // ядро працює, порт зайнятий чи зависло — це не «після оновлення не запускається»
        for p in ["", "port", "hung"] {
            assert_eq!(offer(&fresh, "0.2.1", p, true), None);
        }
        // власна тека ядра: версія застосунку на ядро не впливає
        assert_eq!(offer(&fresh, "0.2.1", "crash", false), None);
        // оновлення вже підтвердилось — падіння пізніше з ним не пов'язане
        assert_eq!(offer(&Marker { ok: true, ..fresh.clone() }, "0.2.1", "crash", true), None);
        // запис про інше оновлення, запису немає, версія та сама
        assert_eq!(offer(&fresh, "0.2.2", "crash", true), None);
        assert_eq!(offer(&Marker::default(), "0.2.1", "crash", true), None);
        assert_eq!(offer(&m("0.2.1", "0.2.1"), "0.2.1", "crash", true), None);
        // після повернення назад на несправну не пропонуємо: кола не буде
        assert_eq!(offer(&Marker { rolled: true, ..m("0.2.1", "0.2.0") }, "0.2.0", "crash", true), None);
        // повернення не відбулось (інсталятор нічого не встановив): працює досі несправна — пропонуємо те саме ще раз
        assert_eq!(offer(&Marker { rolled: true, ..m("0.2.1", "0.2.0") }, "0.2.1", "crash", true), Some("0.2.0".into()));
        assert_eq!(offer(&Marker { rolled: true, ok: true, ..m("0.2.1", "0.2.0") }, "0.2.1", "crash", true), None);
        // лише на старшу версію: підроблений запис не змусить поставити новішу чи ту саму
        assert_eq!(offer(&m("0.3.0", "0.2.1"), "0.2.1", "crash", true), None);
        assert_eq!(offer(&m("0.10.0", "0.9.0"), "0.9.0", "crash", true), None);
        assert_eq!(offer(&m("0.9.0", "0.10.0"), "0.10.0", "crash", true), Some("0.9.0".into()));
        assert_eq!(offer(&Marker { rolled: true, ..m("0.2.1", "0.3.0") }, "0.2.1", "crash", true), None);
        // версія з файла стану йде в адресу: нічого, крім цифр і крапок
        assert_eq!(offer(&m("../../evil", "0.2.1"), "0.2.1", "crash", true), None);
        assert_eq!(offer(&m("0.2.0?x=1", "0.2.1"), "0.2.1", "crash", true), None);
    }

    #[test]
    fn versions_and_address() {
        assert!(plain_version("0.2.1") && plain_version("10.20.300"));
        for bad in ["", "0.2", "0.2.1.4", "v0.2.1", "0.2.x", "0.2.1-beta", "0..1", "1.2.3/../4", "1.2.1234567"] {
            assert!(!plain_version(bad), "{bad}");
        }
        assert_eq!(manifest("0.2.0"), "https://github.com/V-Plum/mozok/releases/download/v0.2.0/latest.json");
    }

    /// Команда, якої немає в переліку дозволених, у зібраному застосунку мовчки відхиляється — це вже траплялось.
    #[test]
    fn every_command_is_allowed() {
        let lib = include_str!("lib.rs");
        let body = lib.split("generate_handler![").nth(1).expect("handler list").split(']').next().unwrap();
        let body: String = body.lines().filter(|l| !l.trim_start().starts_with("//")).collect::<Vec<_>>().join("\n");
        let registered: Vec<String> = body
            .split(',')
            .map(|x| x.trim().rsplit("::").next().unwrap_or("").trim().to_string())
            .filter(|x| !x.is_empty() && !x.starts_with("//"))
            .collect();
        assert!(registered.len() > 20 && registered.contains(&"rollback".to_string()), "{registered:?}");
        let (build, caps) = (include_str!("../build.rs"), include_str!("../capabilities/default.json"));
        // сторінка сервера у вікні клієнта цих команд не має: вона не повинна ні ставити, ні повертати версії
        let remote = include_str!("mode.rs").split("const REMOTE").nth(1).unwrap_or("").split("];").next().unwrap_or("").to_string();
        for c in ["update_begin", "update_skipped", "update_unskip", "rollback"] {
            assert!(remote.contains("allow-set-tray") && !remote.contains(&format!("allow-{}", c.replace('_', "-"))), "{c} must stay out of REMOTE");
        }
        for c in &registered {
            assert!(build.contains(&format!("\"{c}\"")), "{c} is missing in build.rs");
            assert!(caps.contains(&format!("\"allow-{}\"", c.replace('_', "-"))), "{c} is missing in capabilities/default.json");
        }
    }

    #[test]
    fn marker_life() {
        let dir = std::env::temp_dir().join(format!("mozok-rollback-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        assert_eq!(read(&dir), Marker::default());
        let begun1 = begun(&Marker { skip: "0.2.1".into(), ..Default::default() }, "0.2.0", "0.2.2", 5);
        assert_eq!(begun1.skip, "0.2.1"); // пропущена лишається пропущеною, якщо ставлять іншу
        assert_eq!(begun(&Marker { skip: "0.2.1".into(), ..Default::default() }, "0.2.0", "0.2.1", 5).skip, "");
        assert!(write(&dir, &begun1));
        assert_eq!(read(&dir), begun1);
        assert!(confirm(&dir, "0.2.1")); // не та версія — не підтвердження
        assert!(!read(&dir).ok);
        confirm(&dir, "0.2.2");
        assert!(read(&dir).ok);
        assert_eq!(offer(&read(&dir), "0.2.2", "crash", true), None);
        // повернення не встановилось, а ядро несправної версії потім запрацювало: запис закрито, кнопки більше немає
        let stuck = Marker { rolled: true, tell: true, ..m("0.2.1", "0.2.0") };
        assert!(write(&dir, &stuck));
        assert_eq!(offer(&read(&dir), "0.2.1", "crash", true), Some("0.2.0".into()));
        assert!(confirm(&dir, "0.2.1"));
        assert!(read(&dir).ok && !read(&dir).tell);
        assert_eq!(offer(&read(&dir), "0.2.1", "crash", true), None);
        std::fs::write(path(&dir), "{not json").unwrap();
        assert_eq!(read(&dir), Marker::default()); // зіпсований файл — як без запису
        let _ = std::fs::remove_dir_all(&dir);
    }
}
