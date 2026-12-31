//! Налаштування WebView2, яких немає в конфігурації Tauri (AH-250).
//!
//! 1. Типове меню правої кнопки («Друкувати», «Оновити», «Зберегти як») вимкнено зовсім: сторінка показує власне
//!    меню лише з тим, що Mozok уміє зробити з елементом. Подія `contextmenu` сторінці надходить як і раніше.
//! 2. Читання буфера обміну власній сторінці застосунку дозволено без запитання WebView2: пункт «Вставити» у
//!    власному меню інакше щоразу впирався б у системне вікно дозволу. Чужим адресам (сторінка сервера у вікні
//!    клієнта) дозволу не даємо — там лишається Ctrl+V.

use std::time::Duration;

use tauri::{AppHandle, Manager};

pub fn start(app: AppHandle) {
    std::thread::spawn(move || {
        for _ in 0..100 {
            if let Some(w) = app.get_webview_window("main") {
                tune(&w);
                return;
            }
            std::thread::sleep(Duration::from_millis(100));
        }
    });
}

/// Чи це власна сторінка застосунку (а не сторінка іншого комп'ютера у вікні клієнта).
fn own_page(uri: &str) -> bool {
    let u = uri.to_ascii_lowercase();
    ["http://tauri.localhost/", "https://tauri.localhost/", "tauri://localhost/", "http://localhost:1420/"]
        .iter()
        .any(|p| u.starts_with(p) || u == p.trim_end_matches('/'))
}

#[cfg(windows)]
fn tune(w: &tauri::WebviewWindow) {
    use webview2_com::Microsoft::Web::WebView2::Win32::{
        COREWEBVIEW2_PERMISSION_KIND, COREWEBVIEW2_PERMISSION_KIND_CLIPBOARD_READ,
        COREWEBVIEW2_PERMISSION_STATE_ALLOW,
    };
    use webview2_com::{take_pwstr, PermissionRequestedEventHandler};
    use windows_core::PWSTR;
    let _ = w.with_webview(|view| unsafe {
        let Ok(core) = view.controller().CoreWebView2() else { return };
        if let Ok(settings) = core.Settings() {
            let _ = settings.SetAreDefaultContextMenusEnabled(false);
        }
        let mut token = Default::default();
        let _ = core.add_PermissionRequested(
            &PermissionRequestedEventHandler::create(Box::new(|_, args| {
                let Some(args) = args else { return Ok(()) };
                let mut kind = COREWEBVIEW2_PERMISSION_KIND::default();
                args.PermissionKind(&mut kind)?;
                if kind == COREWEBVIEW2_PERMISSION_KIND_CLIPBOARD_READ {
                    let mut uri = PWSTR::null();
                    args.Uri(&mut uri)?;
                    if own_page(&take_pwstr(uri)) {
                        args.SetState(COREWEBVIEW2_PERMISSION_STATE_ALLOW)?;
                    }
                }
                Ok(())
            })),
            &mut token,
        );
    });
}

#[cfg(not(windows))]
fn tune(_w: &tauri::WebviewWindow) {}

#[cfg(test)]
mod tests {
    use super::own_page;

    #[test]
    fn only_the_apps_own_page_may_read_the_clipboard() {
        assert!(own_page("http://tauri.localhost/"));
        assert!(own_page("https://tauri.localhost/index.html"));
        assert!(own_page("HTTP://TAURI.LOCALHOST"));
        assert!(!own_page("http://192.168.1.5:8788/"));
        assert!(!own_page("http://tauri.localhost.evil.example/"));
        assert!(!own_page("https://evil.example/?http://tauri.localhost/"));
    }
}
