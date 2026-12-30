//! Поки вікно сховане чи згорнуте, просимо WebView2 тримати менше пам'яті. Сторінка працює далі
//! (меню трея, стан, наглядач), лише кеші й невикористане віддаються системі.

use std::time::Duration;

use tauri::{AppHandle, Manager};

pub fn start(app: AppHandle) {
    std::thread::spawn(move || {
        let mut last: Option<bool> = None;
        loop {
            std::thread::sleep(Duration::from_secs(1));
            let Some(w) = app.get_webview_window("main") else { continue };
            let seen = w.is_visible().unwrap_or(true) && !w.is_minimized().unwrap_or(false);
            if last != Some(seen) {
                // Після запуску даємо сторінці завантажитись, перш ніж стискати.
                if last.is_none() && !seen {
                    std::thread::sleep(Duration::from_secs(15));
                }
                set_low(&w, !seen);
                last = Some(seen);
            }
        }
    });
}

#[cfg(windows)]
fn set_low(w: &tauri::WebviewWindow, low: bool) {
    use webview2_com::Microsoft::Web::WebView2::Win32::{
        ICoreWebView2_19, COREWEBVIEW2_MEMORY_USAGE_TARGET_LEVEL_LOW,
        COREWEBVIEW2_MEMORY_USAGE_TARGET_LEVEL_NORMAL,
    };
    use windows_core::Interface;
    let _ = w.with_webview(move |view| unsafe {
        let level = if low {
            COREWEBVIEW2_MEMORY_USAGE_TARGET_LEVEL_LOW
        } else {
            COREWEBVIEW2_MEMORY_USAGE_TARGET_LEVEL_NORMAL
        };
        // Старий WebView2 цього не вміє — тоді просто лишається як є.
        if let Ok(core) = view.controller().CoreWebView2() {
            if let Ok(core) = core.cast::<ICoreWebView2_19>() {
                let _ = core.SetMemoryUsageTargetLevel(level);
            }
        }
    });
}

#[cfg(not(windows))]
fn set_low(_w: &tauri::WebviewWindow, _low: bool) {}
