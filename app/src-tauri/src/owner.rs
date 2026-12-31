//! Підпис власника (AH-253). Ключ живе лише в пам'яті оболонки та ядра; сторінці його не видають — вона просить
//! підписати конкретний запит. Формат і зміст підпису — той самий, що перевіряє ядро (core/aihome_cc/owner.py).

use hmac::{Hmac, KeyInit, Mac};
use sha2::{Digest, Sha256};

fn hex(bytes: &[u8]) -> String {
    bytes.iter().map(|b| format!("{b:02x}")).collect()
}

/// Новий ключ: 32 випадкові байти. Без випадковості ключа немає зовсім — ядро тоді працює як без оболонки
/// (за токеном) і пише про це в журнал; передбачуваний ключ був би гірший.
pub fn new_key() -> String {
    let mut bytes = [0u8; 32];
    match getrandom::getrandom(&mut bytes) {
        Ok(()) => hex(&bytes),
        Err(e) => {
            eprintln!("owner: немає джерела випадковості ({e}): ключ власника не створено");
            String::new()
        }
    }
}

/// Адресат підписів вікна — завжди ядро. Для хоста терміналів підписує лише саме ядро, тож підпис, який
/// сторінку вмовили зробити, до хоста не підійде, хай яку мітку запуску їй підсунули.
const AUDIENCE: &str = "core";

fn mac(key: &str, ts: &str, nonce: &str, boot: &str, method: &str, target: &str, body_sha: &str) -> String {
    let msg = [ts, nonce, AUDIENCE, boot, &method.to_ascii_uppercase(), target, body_sha].join("\n");
    let mut m = Hmac::<Sha256>::new_from_slice(key.as_bytes()).expect("HMAC бере ключ будь-якої довжини");
    m.update(msg.as_bytes());
    hex(&m.finalize().into_bytes())
}

/// Що оболонка взагалі підписує: мітку запуску у вигляді, який видає ядро (32 шістнадцяткові знаки), читання
/// чи запис, і лише адреси API ядра без керівних символів (поля підпису розділяє новий рядок). Мітку й адресу
/// сторінка бере з відповідей сервера, тож їм тут не вірять на слово.
fn signable(boot: &str, method: &str, target: &str) -> bool {
    boot.len() == 32
        && boot.bytes().all(|b| b.is_ascii_hexdigit())
        && matches!(method.to_ascii_uppercase().as_str(), "GET" | "POST")
        && target.starts_with("/api/v1/")
        && target.bytes().all(|b| b.is_ascii_graphic())
}

/// «час.число.підпис» для одного запиту. `body_sha` — готовий відбиток тіла (для двійкових тіл), інакше
/// відбиток рахується з `body`. Без ключа — порожній рядок.
pub fn sign(key: &str, boot: &str, method: &str, target: &str, body: Option<&str>, body_sha: Option<&str>) -> String {
    if key.is_empty() || !signable(boot, method, target) {
        return String::new();
    }
    let sha = match body_sha {
        Some(s) if s.len() == 64 && s.bytes().all(|b| b.is_ascii_hexdigit()) => s.to_ascii_lowercase(),
        _ => hex(&Sha256::digest(body.unwrap_or("").as_bytes())),
    };
    let ts = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0)
        .to_string();
    let mut n = [0u8; 12];
    if getrandom::getrandom(&mut n).is_err() {
        return String::new();
    }
    let nonce = hex(&n);
    let sig = mac(key, &ts, &nonce, boot, method, target, &sha);
    format!("{ts}.{nonce}.{sig}")
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn keys_are_long_and_differ() {
        let (a, b) = (new_key(), new_key());
        assert_eq!(a.len(), 64);
        assert_ne!(a, b);
    }

    /// Той самий підпис, що рахує ядро: значення взято з core/aihome_cc/owner.py для цих самих даних.
    #[test]
    fn signature_matches_the_core() {
        let key = "K".repeat(64);
        let sha = hex(&Sha256::digest(br#"{"a":1}"#));
        assert_eq!(mac(&key, "1700000000", "abc", &"0".repeat(32), "post", "/api/v1/x?y=1", &sha), "b582ac46500becfe24611ff2c38371c7983a0f96c98e03262c05c2a04b80ca1b");
    }

    #[test]
    fn stamp_shape_and_no_key() {
        let b = "0123456789abcdef".repeat(2);
        assert_eq!(sign("", &b, "GET", "/api/v1/x", None, None), "");
        let s = sign("k", &b, "GET", "/api/v1/x", None, None);
        let parts: Vec<&str> = s.split('.').collect();
        assert_eq!(parts.len(), 3);
        assert_eq!(parts[1].len(), 24);
        assert_eq!(parts[2].len(), 64);
        assert_ne!(s, sign("k", &b, "GET", "/api/v1/x", None, None));
        // чужий «відбиток» не з 64 шістнадцяткових знаків не підписується як є
        let a = sign("k", &b, "POST", "/api/v1/x", Some("body"), Some("zz"));
        assert_eq!(a.split('.').count(), 3);
    }

    #[test]
    fn signs_only_requests_to_the_core_api() {
        let b = "0123456789abcdef".repeat(2);
        assert!(signable(&b, "post", "/api/v1/chats/abc?x=1"));
        assert!(!signable(&b, "GET", "/sessions/jarvis/io")); // хост терміналів — не адресат вікна
        assert!(!signable(&b, "GET", "/api/v1/x\nGET\n/y"));
        assert!(!signable(&b, "GET", "/api/v1/x y"));
        assert!(!signable(&b, "DELETE", "/api/v1/x"));
        assert!(!signable("short", "GET", "/api/v1/x"));
        assert!(!signable(&format!("{}\nGET", &b[..28]), "GET", "/api/v1/x"));
        assert_eq!(sign("k", &b, "GET", "/sessions/jarvis/io", None, None), "");
    }
}
