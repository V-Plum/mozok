//! Linux: пакет із новою версією вікна ставить `mozok update` (AH-322), а відкрите вікно далі працює зі старою
//! програмою. Щойно його сховали чи згорнули, воно мовчки переходить на нову: у треї лишається той самий Mozok.

use tauri::AppHandle;

#[cfg(not(target_os = "linux"))]
pub fn when_hidden(_app: &AppHandle) {}

/// Так Linux показує шлях до програми, файл якої вже замінили.
#[cfg(any(target_os = "linux", test))]
fn replaced(exe: &str) -> Option<&str> {
    exe.strip_suffix(" (deleted)")
}

#[cfg(target_os = "linux")]
pub fn when_hidden(app: &AppHandle) {
    use std::os::unix::process::CommandExt;
    use tauri::Manager;
    let Ok(link) = std::fs::read_link("/proc/self/exe") else { return };
    let Some(path) = link.to_str().and_then(replaced).map(std::path::PathBuf::from) else { return };
    let seen = || app.get_webview_window("main").is_none_or(|w| w.is_visible().unwrap_or(true) && !w.is_minimized().unwrap_or(false));
    if !path.is_file() || seen() {
        return;
    }
    // Спершу дочекатись, доки пакет стане на місце цілком, а не лише його програма.
    std::thread::sleep(std::time::Duration::from_secs(5));
    if seen() {
        return; // людина саме відкрила вікно
    }
    app.cleanup_before_exit();
    let e = std::process::Command::new(&path).arg("--hidden").exec();
    eprintln!("renew: {}: {e}", path.display());
    app.exit(1);
}

#[cfg(test)]
mod tests {
    #[test]
    fn a_replaced_program_is_noticed() {
        assert_eq!(super::replaced("/usr/bin/mozok-desktop (deleted)"), Some("/usr/bin/mozok-desktop"));
        assert_eq!(super::replaced("/usr/bin/mozok-desktop"), None);
    }
}
