//! Те саме, що робить webview.rs у Windows, для WebKitGTK (AH-322).
//!
//! Невідомий сертифікат WebKitGTK не пропускає й сам. Сертифікат запам'ятованого сервера (перевірка та сама, pin.rs)
//! додаємо до винятків вікна наперед, а якщо він змінився саме під час відкриття — за сигналом про відмову. Решта — відмова.
//! Виняток діє для саме цього сертифіката на саме цьому хості, зокрема для каналу подій, і лише до закриття вікна.

use gio::prelude::*;
use tauri::{AppHandle, Manager};
use webkit2gtk::{PermissionRequestExt, WebContextExt, WebViewExt};

use super::known_server;

/// Дозволити вікну сертифікат, який сервер має зараз; корінь перевірено знайомством (mode.rs). Чекати на сигнал WebKitGTK
/// не можна: він надходить лише для самої сторінки, а сервер міняє сертифікат зі зміною адреси — відкрита сторінка
/// тоді втратила б запити й канал подій і нікому про це не сказала б.
pub fn accept(app: &AppHandle) {
    let mode = app.state::<crate::mode::Mode>();
    let (leaf, Some((url, _)), Some(w)) = (mode.leaf(), mode.trusted(), app.get_webview_window("main")) else { return };
    let Some(host) = url.host_str().map(str::to_string) else { return };
    if leaf.is_empty() {
        return;
    }
    let _ = w.with_webview(move |view| match gio::TlsCertificate::from_pem(&crate::pin::to_pem(&leaf)) {
        Ok(cert) => {
            if let Some(context) = view.inner().context() {
                context.allow_tls_certificate_for_host(&cert, &host);
            }
        }
        Err(e) => eprintln!("webview: сертифікат сервера не прочитано: {e}"),
    });
}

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
        // Власної сторінки помилки рушій не показує: вона стерла б екран з'єднання, а той пробує знову що три секунди.
        view.connect_load_failed(|_, _, uri, e| {
            eprintln!("webview: {} не відкрилось: {e}", uri.split('#').next().unwrap_or_default());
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
