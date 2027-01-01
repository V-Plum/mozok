//! Налаштування WebView2, яких немає в конфігурації Tauri (AH-250).
//!
//! 1. Типове меню правої кнопки («Друкувати», «Оновити», «Зберегти як») вимкнено зовсім: сторінка показує власне
//!    меню лише з тим, що Mozok уміє зробити з елементом. Подія `contextmenu` сторінці надходить як і раніше.
//! 2. Читання буфера обміну власній сторінці застосунку дозволено без запитання WebView2: пункт «Вставити» у
//!    власному меню інакше щоразу впирався б у системне вікно дозволу. Чужим адресам (сторінка сервера у вікні
//!    клієнта) відмовляємо теж без запитання — там лишається Ctrl+V.
//! 3. Сертифікат сервера, до якого під'єднано клієнт (AH-187), WebView2 не знає: його перевіряє pin.rs за коренем,
//!    запам'ятованим під час під'єднання. Будь-який інший невідомий сертифікат — відмова без сторінки «однаково продовжити».

use std::time::Duration;

use tauri::{AppHandle, Manager, Url};

use crate::pin;

#[cfg(target_os = "linux")]
mod linux;
#[cfg(target_os = "linux")]
use linux::tune;
#[cfg(target_os = "linux")]
pub use linux::{accept, forget};

/// Сертифікат, який сервер має зараз. WebView2 питає про кожен сам, тож там робити нічого.
#[cfg(not(target_os = "linux"))]
pub fn accept(_app: &AppHandle) {}

pub fn start(app: AppHandle) {
    std::thread::spawn(move || {
        for _ in 0..100 {
            if let Some(w) = app.get_webview_window("main") {
                tune(&w);
                return;
            }
            std::thread::sleep(Duration::from_millis(100));
        }
        eprintln!("webview: вікно не з'явилось, типове меню й запит дозволу лишились як були");
    });
}

/// Чи це власна сторінка застосунку (а не сторінка іншого комп'ютера у вікні клієнта).
fn own_page(uri: &str) -> bool {
    let u = uri.to_ascii_lowercase();
    let dev = cfg!(debug_assertions); // адреса розробки своя лише в збірці для розробки
    ["http://tauri.localhost/", "https://tauri.localhost/", "tauri://localhost/"]
        .iter()
        .chain(dev.then_some(&"http://localhost:1420/"))
        .any(|p| u.starts_with(p) || u == p.trim_end_matches('/'))
}

/// Чи пустити вікно до сервера із сертифікатом, якого не знає Windows.
fn known_server(uri: &str, pem: &str, trusted: Option<(Url, Vec<u8>)>) -> bool {
    let (Ok(at), Some((url, ca)), Some(leaf)) = (Url::parse(uri), trusted, pin::from_pem(pem)) else { return false };
    // Канал подій іде як wss:// на той самий хост і порт.
    let same = matches!(at.scheme(), "https" | "wss") && at.host_str() == url.host_str() && at.port_or_known_default() == url.port_or_known_default();
    same && pin::check(&leaf, &ca, rustls::pki_types::UnixTime::now()).is_ok()
}

/// Забути рішення про сертифікати, прийняті в цьому запуску: клієнта під'єднано до іншого сервера або з новим ключем.
#[cfg(windows)]
pub fn forget(app: &AppHandle) {
    use webview2_com::ClearServerCertificateErrorActionsCompletedHandler;
    use webview2_com::Microsoft::Web::WebView2::Win32::ICoreWebView2_14;
    use windows_core::Interface;
    let Some(w) = app.get_webview_window("main") else { return };
    let _ = w.with_webview(|view| unsafe {
        let Ok(core) = view.controller().CoreWebView2().and_then(|c| c.cast::<ICoreWebView2_14>()) else { return };
        let _ = core.ClearServerCertificateErrorActions(&ClearServerCertificateErrorActionsCompletedHandler::create(Box::new(|_| Ok(()))));
    });
}

#[cfg(not(any(windows, target_os = "linux")))]
pub fn forget(_app: &AppHandle) {}

#[cfg(windows)]
unsafe fn watch_certificates(core: &webview2_com::Microsoft::Web::WebView2::Win32::ICoreWebView2, app: AppHandle) -> windows_core::Result<()> {
    use webview2_com::Microsoft::Web::WebView2::Win32::{
        COREWEBVIEW2_SERVER_CERTIFICATE_ERROR_ACTION_ALWAYS_ALLOW, COREWEBVIEW2_SERVER_CERTIFICATE_ERROR_ACTION_CANCEL, ICoreWebView2_14,
    };
    use webview2_com::{ServerCertificateErrorDetectedEventHandler, take_pwstr};
    use windows_core::{Interface, PWSTR};
    let mut token = Default::default();
    unsafe {
        core.cast::<ICoreWebView2_14>()?.add_ServerCertificateErrorDetected(
            &ServerCertificateErrorDetectedEventHandler::create(Box::new(move |_, args| {
                let Some(args) = args else { return Ok(()) };
                args.SetAction(COREWEBVIEW2_SERVER_CERTIFICATE_ERROR_ACTION_CANCEL)?;
                let (mut uri, mut pem) = (PWSTR::null(), PWSTR::null());
                args.RequestUri(&mut uri)?;
                args.ServerCertificate()?.ToPemEncoding(&mut pem)?;
                if known_server(&take_pwstr(uri), &take_pwstr(pem), app.state::<crate::mode::Mode>().trusted()) {
                    args.SetAction(COREWEBVIEW2_SERVER_CERTIFICATE_ERROR_ACTION_ALWAYS_ALLOW)?;
                }
                Ok(())
            })),
            &mut token,
        )
    }
}

#[cfg(windows)]
fn tune(w: &tauri::WebviewWindow) {
    use webview2_com::Microsoft::Web::WebView2::Win32::{
        COREWEBVIEW2_PERMISSION_KIND, COREWEBVIEW2_PERMISSION_KIND_CLIPBOARD_READ,
        COREWEBVIEW2_PERMISSION_STATE_ALLOW, COREWEBVIEW2_PERMISSION_STATE_DENY,
    };
    use webview2_com::{take_pwstr, PermissionRequestedEventHandler};
    use windows_core::PWSTR;
    let app = w.app_handle().clone();
    let done = w.with_webview(move |view| unsafe {
        let Ok(core) = view.controller().CoreWebView2() else {
            eprintln!("webview: немає CoreWebView2");
            return;
        };
        let menus = core.Settings().and_then(|s| s.SetAreDefaultContextMenusEnabled(false));
        if let Err(e) = menus {
            eprintln!("webview: типове меню не вимкнено: {e}");
        }
        if let Err(e) = watch_certificates(&core, app) {
            eprintln!("webview: сертифікат сервера перевіряти нема чим, клієнт відкриє лише http: {e}");
        }
        let mut token = Default::default();
        let handler = core.add_PermissionRequested(
            &PermissionRequestedEventHandler::create(Box::new(|_, args| {
                let Some(args) = args else { return Ok(()) };
                let mut kind = COREWEBVIEW2_PERMISSION_KIND::default();
                args.PermissionKind(&mut kind)?;
                if kind == COREWEBVIEW2_PERMISSION_KIND_CLIPBOARD_READ {
                    let mut uri = PWSTR::null();
                    args.Uri(&mut uri)?;
                    let own = own_page(&take_pwstr(uri));
                    args.SetState(if own { COREWEBVIEW2_PERMISSION_STATE_ALLOW } else { COREWEBVIEW2_PERMISSION_STATE_DENY })?;
                }
                Ok(())
            })),
            &mut token,
        );
        if let Err(e) = handler {
            eprintln!("webview: дозвіл на буфер обміну не налаштовано: {e}");
        }
    });
    if let Err(e) = done {
        eprintln!("webview: налаштування не застосовано: {e}");
    }
}

#[cfg(not(any(windows, target_os = "linux")))]
fn tune(_w: &tauri::WebviewWindow) {}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_the_paired_server_passes_with_its_own_certificate() {
        let ca = pin::from_pem(include_str!("../testdata/ca.pem")).unwrap();
        let other = pin::from_pem(include_str!("../testdata/other-ca.pem")).unwrap();
        let leaf = include_str!("../testdata/leaf.pem");
        let home = Url::parse("https://home-pc:8788/").unwrap();
        let to = |uri: &str, pem: &str, ca: &[u8]| known_server(uri, pem, Some((home.clone(), ca.to_vec())));
        // Чинність тут не перевіряється: вік тестового сертифіката — справа тестів pin.rs.
        let in_date = pin::check(&pin::from_pem(leaf).unwrap(), &ca, rustls::pki_types::UnixTime::now()).is_ok();
        assert_eq!(to("https://home-pc:8788/x", leaf, &ca), in_date);
        assert_eq!(to("wss://home-pc:8788/api/v1/events", leaf, &ca), in_date);
        for uri in ["https://home-pc:8123/", "https://other-pc:8788/", "http://home-pc:8788/", "https://home-pc.evil.example:8788/", "junk"] {
            assert!(!to(uri, leaf, &ca), "{uri}");
        }
        assert!(!to("https://home-pc:8788/", leaf, &other));
        assert!(!to("https://home-pc:8788/", "", &ca));
        assert!(!known_server("https://home-pc:8788/", leaf, None));
    }

    #[test]
    fn only_the_apps_own_page_may_read_the_clipboard() {
        assert!(own_page("http://tauri.localhost/"));
        assert!(own_page("https://tauri.localhost/index.html"));
        assert!(own_page("HTTP://TAURI.LOCALHOST"));
        assert_eq!(own_page("http://localhost:1420/"), cfg!(debug_assertions));
        assert!(!own_page("http://192.168.1.5:8788/"));
        assert!(!own_page("http://tauri.localhost.evil.example/"));
        assert!(!own_page("https://evil.example/?http://tauri.localhost/"));
    }
}
