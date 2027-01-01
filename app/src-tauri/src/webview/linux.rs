//! Те саме, що робить webview.rs у Windows, для WebKitGTK (AH-322).
//!
//! Невідомий сертифікат WebKitGTK не пропускає й сам, а про відмову каже сигналом. Сертифікат запам'ятованого
//! сервера (перевірка та сама, pin.rs) додаємо до винятків вікна й відкриваємо адресу ще раз; решта — відмова.
//! Виняток діє для саме цього сертифіката на саме цьому хості, зокрема для каналу подій, і лише до закриття вікна.

use gio::prelude::*;
use tauri::{AppHandle, Manager};
use webkit2gtk::{PermissionRequestExt, WebContextExt, WebViewExt};

use super::known_server;

/// Прибрати виняток WebKitGTK не вміє. Він належить одному сертифікатові, який людина вже прийняла, а адресу нового
/// сервера вікно відкриє лише після перевірки за його власним коренем, тож забувати тут нічого.
pub fn forget(_app: &AppHandle) {}

pub fn tune(w: &tauri::WebviewWindow) {
    let app = w.app_handle().clone();
    let done = w.with_webview(move |view| {
        let view = view.inner();
        view.connect_context_menu(|_, _, _, _| true); // меню показує сама сторінка
        // Мікрофон, камера, місце, буфер обміну: сторінці нічого з цього не треба, голос слухає оболонка.
        view.connect_permission_request(|_, asked| {
            asked.deny();
            true
        });
        let allowed = std::cell::RefCell::new(String::new());
        view.connect_load_failed_with_tls_errors(move |view, uri, cert, _| {
            let trusted = app.state::<crate::mode::Mode>().trusted();
            let pem = cert.property::<Option<String>>("certificate-pem").unwrap_or_default();
            let host = tauri::Url::parse(uri).ok().and_then(|u| u.host_str().map(str::to_string));
            let (Some(context), Some(host), true) = (view.context(), host, known_server(uri, &pem, trusted)) else {
                eprintln!("webview: сертифікат сервера не той, якому довіряє вікно");
                return true;
            };
            // Виняток уже є, а сторінка все одно не відкрилась: ще раз те саме нічого не змінить.
            if allowed.replace(pem.clone()) == pem {
                return true;
            }
            context.allow_tls_certificate_for_host(cert, &host);
            view.load_uri(uri);
            true
        });
    });
    if let Err(e) = done {
        eprintln!("webview: налаштування не застосовано: {e}");
    }
}
