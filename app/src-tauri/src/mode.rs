//! Роль цього комп'ютера (AH-185): «сервер» веде дім сам, «клієнт» лише показує Mozok із сервера в
//! тій самій мережі. Клієнт не запускає ні ядра, ні служб, ні агентів.
//!
//! Вікно клієнта відкриває сторінку, яку роздає сам сервер, тож інтерфейс завжди тієї ж версії, що й
//! ядро, а ключ пристрою (cookie) лежить у профілі WebView2. Сторінка сервера отримує від оболонки
//! лише вузький перелік команд (REMOTE): трей, вікно, автозапуск, підписані оновлення.

use std::io::{Read, Write};
use std::net::{IpAddr, Ipv4Addr, SocketAddr, TcpStream, ToSocketAddrs, UdpSocket};
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::Mutex;
use std::time::{Duration, Instant};

use serde::{Deserialize, Serialize};
use tauri::{ipc::CapabilityBuilder, AppHandle, Manager, Url};

/// Версія договору «сторінка ↔ оболонка»; сервер із новішою просить оновити клієнт.
const SHELL_API: u64 = 1;
const PORT: u16 = 8788;
const PROBE: &[u8] = b"MOZOK-DISCOVER 1";
/// Сторінка сервера не озвалась одразу після відкриття / замовкла пізніше.
const FIRST_BEAT: u64 = 25;
const SILENCE: u64 = 180;

const REMOTE: &[&str] = &[
    "allow-launch-intent",
    "allow-set-shell",
    "allow-set-tray",
    "allow-set-tray-labels",
    "allow-set-hold",
    "allow-notify",
    "allow-ui-alive",
    "allow-shell-mode",
    "allow-open-setup",
    "allow-voice-info",
    "allow-voice-set",
    "allow-voice-listen",
    "allow-voice-play",
    "allow-voice-stop",
    "allow-voice-cue",
    "core:event:default",
    "core:app:allow-version",
    "core:resources:default",
    "core:window:default",
    "core:window:allow-show",
    "core:window:allow-set-focus",
    "core:window:allow-request-user-attention",
    "core:window:allow-set-theme",
    "autostart:allow-enable",
    "autostart:allow-disable",
    "autostart:allow-is-enabled",
    "updater:default",
    "process:allow-restart",
];

#[derive(Clone, Copy, PartialEq, Serialize, Deserialize, Debug)]
#[serde(rename_all = "lowercase")]
pub enum Role {
    Server,
    Client,
}

#[derive(Clone, Default, Serialize, Deserialize)]
#[serde(default)]
struct Saved {
    role: Option<Role>,
    url: String,
    name: String,
    /// Налаштування сторінки сервера, потрібні ще до з'єднання з ним.
    start_hidden: bool,
    look: String,
    /// Власна тека ядра замість вбудованого (розробка, дім із власними скриптами).
    #[serde(skip_serializing_if = "String::is_empty")]
    core_dir: String,
}

/// Тека стану оболонки. Змінна потрібна для другого, тестового екземпляра.
pub fn home_dir() -> PathBuf {
    if let Ok(dir) = std::env::var("MOZOK_HOME") {
        return PathBuf::from(dir);
    }
    PathBuf::from(std::env::var("LOCALAPPDATA").unwrap_or_else(|_| ".".into())).join("Mozok")
}

pub struct Mode {
    saved: Mutex<Saved>,
    /// Адреса власної сторінки застосунку: сюди вікно повертається, коли сервер зник.
    home: Mutex<Option<Url>>,
    /// Номер режиму: зміна ролі зупиняє потік нагляду попереднього.
    epoch: AtomicU64,
    beat: AtomicU64,
    fresh: AtomicBool,
}

impl Mode {
    pub fn load() -> Mode {
        let saved = std::fs::read_to_string(home_dir().join("shell.json"))
            .ok()
            .and_then(|t| serde_json::from_str(&t).ok())
            .unwrap_or_default();
        Mode {
            saved: Mutex::new(saved),
            home: Mutex::new(None),
            epoch: AtomicU64::new(0),
            beat: AtomicU64::new(0),
            fresh: AtomicBool::new(false),
        }
    }

    pub fn core_dir(&self) -> Option<String> {
        Some(self.saved.lock().unwrap().core_dir.clone())
    }

    pub fn is_client(&self) -> bool {
        self.saved.lock().unwrap().role == Some(Role::Client)
    }

    pub fn is_server(&self) -> bool {
        self.saved.lock().unwrap().role == Some(Role::Server)
    }

    fn store(&self, s: &Saved) -> std::io::Result<()> {
        let dir = home_dir();
        std::fs::create_dir_all(&dir)?;
        let tmp = dir.join("shell.json.tmp");
        std::fs::write(&tmp, serde_json::to_string_pretty(s)?)?;
        std::fs::rename(tmp, dir.join("shell.json"))
    }

    /// Вигляд і «запускати згорнутим» клієнта: екран з'єднання показується до сторінки сервера.
    pub fn remember(&self, start_hidden: bool, look: String) {
        let mut s = self.saved.lock().unwrap();
        if s.role != Some(Role::Client) || look.len() > 2000 || (s.start_hidden == start_hidden && s.look == look) {
            return;
        }
        s.start_hidden = start_hidden;
        s.look = look;
        let _ = self.store(&s);
    }

    /// Сторінка жива. true — це перший стук щойно відкритої сторінки сервера.
    pub fn ui_beat(&self) -> bool {
        self.beat.store(crate::supervisor::now(), Ordering::Relaxed);
        self.fresh.swap(false, Ordering::Relaxed)
    }
}

#[derive(Serialize)]
pub struct ModeInfo {
    role: Option<Role>,
    url: String,
    name: String,
    device: String,
    /// Чи є на цьому комп'ютері ядро: без нього сервером він бути не може.
    core: bool,
    quiet: bool,
    look: String,
}

fn device_name() -> String {
    std::env::var("COMPUTERNAME").unwrap_or_default()
}

pub fn info(app: &AppHandle, intent: &crate::Intent) -> ModeInfo {
    let mode = app.state::<Mode>();
    let mut home = mode.home.lock().unwrap();
    if home.is_none() {
        // Першою питає завжди власна сторінка застосунку.
        *home = app.get_webview_window("main").and_then(|w| w.url().ok()).map(|mut u| {
            u.set_query(None);
            u.set_fragment(None);
            u
        });
    }
    let s = mode.saved.lock().unwrap();
    ModeInfo {
        role: s.role,
        url: s.url.clone(),
        name: s.name.clone(),
        device: device_name(),
        core: app.state::<crate::supervisor::Supervisor>().managed(),
        quiet: intent.hidden || (s.start_hidden && intent.page.is_none() && intent.action.is_none()),
        look: s.look.clone(),
    }
}

/// Власна сторінка застосунку: екран з'єднання або вибір ролі.
pub fn go_home(app: &AppHandle, setup: bool) {
    let mode = app.state::<Mode>();
    mode.beat.store(0, Ordering::Relaxed);
    crate::set_connected(app, false);
    let home = mode.home.lock().unwrap().clone();
    if let (Some(mut url), Some(w)) = (home, app.get_webview_window("main")) {
        url.set_query(setup.then_some("setup=1"));
        let _ = w.navigate(url);
    }
}

/// Записує роль і одразу переходить на неї: сервер запускає ядро, клієнт його не має.
pub fn set_role(app: &AppHandle, role: Role, url: String, name: String) -> Result<(), String> {
    let mode = app.state::<Mode>();
    let url = if role == Role::Client { normalize(&url)?.to_string() } else { String::new() };
    {
        let mut s = mode.saved.lock().unwrap();
        let next = Saved { role: Some(role), url, name: name.chars().take(80).collect(), ..s.clone() };
        mode.store(&next).map_err(|_| "save".to_string())?;
        *s = next;
    }
    let sup = app.state::<crate::supervisor::Supervisor>();
    match role {
        Role::Client => {
            sup.release(); // ядра тут більше немає; сторінка вже попросила його завершитись
            watch(app.clone());
        }
        Role::Server => {
            mode.epoch.fetch_add(1, Ordering::Relaxed);
            mode.beat.store(0, Ordering::Relaxed);
            crate::set_connected(app, true);
            crate::supervisor::start(app.clone());
        }
    }
    Ok(())
}

/// Відкриває у вікні сторінку збереженого сервера й дає їй вузькі права.
pub fn open(app: &AppHandle) -> Result<(), String> {
    let mode = app.state::<Mode>();
    let url = {
        let s = mode.saved.lock().unwrap();
        if s.role != Some(Role::Client) {
            return Err("role".into());
        }
        normalize(&s.url)?
    };
    let origin = url.as_str().trim_end_matches('/').to_string();
    let mut cap = CapabilityBuilder::new(format!("server-{}", origin.replace(|c: char| !c.is_ascii_alphanumeric(), "-")))
        .local(false)
        .window("main")
        .remote(format!("{origin}/*"));
    for p in REMOTE {
        cap = cap.permission(*p);
    }
    app.add_capability(cap).map_err(|e| e.to_string())?;
    mode.fresh.store(true, Ordering::Relaxed);
    mode.beat.store(crate::supervisor::now(), Ordering::Relaxed);
    let w = app.get_webview_window("main").ok_or("window")?;
    w.navigate(url).map_err(|e| e.to_string())
}

/// Нагляд клієнта: сторінка сервера мовчить — вікно повертається на екран з'єднання.
pub fn watch(app: AppHandle) {
    let epoch = app.state::<Mode>().epoch.fetch_add(1, Ordering::Relaxed) + 1;
    crate::set_connected(&app, false);
    std::thread::spawn(move || {
        let mode = app.state::<Mode>();
        let mut last = Instant::now();
        loop {
            std::thread::sleep(Duration::from_secs(2));
            if mode.epoch.load(Ordering::Relaxed) != epoch {
                return;
            }
            let beat = mode.beat.load(Ordering::Relaxed);
            // Комп'ютер спав — тиша сторінки нічого не означає, рахуємо заново.
            if last.elapsed() > Duration::from_secs(15) && beat != 0 {
                mode.beat.store(crate::supervisor::now(), Ordering::Relaxed);
                last = Instant::now();
                continue;
            }
            last = Instant::now();
            let limit = if mode.fresh.load(Ordering::Relaxed) { FIRST_BEAT } else { SILENCE };
            if beat != 0 && crate::supervisor::now().saturating_sub(beat) > limit {
                go_home(&app, false);
            }
        }
    });
}

// ---- адреса, знайомство й пошук ----

/// «home-pc», «192.168.1.5:8788», «http://…» → http://хост:порт/. Лише http і лише корінь.
fn normalize(address: &str) -> Result<Url, String> {
    let text = address.trim();
    let bad = || "address".to_string();
    let full = if text.contains("://") { text.to_string() } else { format!("http://{text}") };
    let mut url = Url::parse(&full).map_err(|_| bad())?;
    if url.scheme() != "http" || url.host_str().is_none_or(str::is_empty) || !url.username().is_empty() {
        return Err(bad());
    }
    // Порт 80 парсер вважає типовим і прибирає; Mozok на ньому не живе, тож без порту — наш типовий.
    if url.port().is_none() {
        url.set_port(Some(PORT)).map_err(|_| bad())?;
    }
    url.set_path("/");
    url.set_query(None);
    url.set_fragment(None);
    Ok(url)
}

fn is_home(ip: &Ipv4Addr) -> bool {
    ip.is_private() || ip.is_loopback() || ip.is_link_local()
}

/// Адреси хоста в домашній мережі. Публічні відкидаємо: код під'єднання назовні не піде.
fn resolve(host: &str, port: u16) -> Vec<SocketAddr> {
    (host, port)
        .to_socket_addrs()
        .map(|all| all.filter(|a| matches!(a.ip(), IpAddr::V4(v4) if is_home(&v4))).collect())
        .unwrap_or_default()
}

#[derive(Serialize, Clone, Debug)]
pub struct Server {
    name: String,
    url: String,
    /// Сервер новіший за цю оболонку: спершу оновити клієнт.
    newer: bool,
}

/// GET /api/v1/web/hello: чи справді за адресою Mozok. Помилка — код: address, unreachable, other.
pub fn probe(address: &str) -> Result<Server, String> {
    let url = normalize(address)?;
    let (host, port) = (url.host_str().unwrap_or_default(), url.port().unwrap_or(PORT));
    let gone = |_| "unreachable".to_string();
    let addr = *resolve(host, port).first().ok_or("unreachable")?;
    let mut s = TcpStream::connect_timeout(&addr, Duration::from_secs(3)).map_err(|e| gone(e))?;
    let _ = s.set_read_timeout(Some(Duration::from_secs(4)));
    let _ = s.set_write_timeout(Some(Duration::from_secs(4)));
    s.write_all(format!("GET /api/v1/web/hello HTTP/1.1\r\nHost: {host}:{port}\r\nConnection: close\r\n\r\n").as_bytes())
        .map_err(|e| gone(e))?;
    let mut raw = Vec::new();
    s.take(64 * 1024).read_to_end(&mut raw).map_err(|e| gone(e))?;
    let text = String::from_utf8_lossy(&raw);
    let v: serde_json::Value = text
        .split_once("\r\n\r\n")
        .and_then(|(_, body)| serde_json::from_str(body).ok())
        .unwrap_or_default();
    if v["product"] != "mozok" {
        return Err("other".into());
    }
    Ok(Server {
        name: v["name"].as_str().unwrap_or(host).chars().take(80).collect(),
        url: url.to_string(),
        newer: v["shell"].as_u64().unwrap_or(0) > SHELL_API,
    })
}

/// Питає мережу «хто тут Mozok?» з кожного мережевого інтерфейсу; чекає півтори секунди.
pub fn discover() -> Vec<Server> {
    let mut own: Vec<Ipv4Addr> = resolve(&device_name(), 0)
        .iter()
        .filter_map(|a| if let IpAddr::V4(v) = a.ip() { Some(v) } else { None })
        .collect();
    own.push(Ipv4Addr::UNSPECIFIED);
    let socks: Vec<UdpSocket> = own
        .iter()
        .filter_map(|ip| {
            let s = UdpSocket::bind((*ip, 0)).ok()?;
            s.set_broadcast(true).ok()?;
            s.set_read_timeout(Some(Duration::from_millis(100))).ok()?;
            s.send_to(PROBE, (Ipv4Addr::BROADCAST, PORT)).ok()?;
            Some(s)
        })
        .collect();
    let mut found: Vec<Server> = Vec::new();
    let until = Instant::now() + Duration::from_millis(1500);
    let mut buf = [0u8; 1024];
    while Instant::now() < until && !socks.is_empty() {
        for s in &socks {
            let Ok((n, from)) = s.recv_from(&mut buf) else { continue };
            let IpAddr::V4(ip) = from.ip() else { continue };
            let Ok(v) = serde_json::from_slice::<serde_json::Value>(&buf[..n]) else { continue };
            let port = v["port"].as_u64().and_then(|p| u16::try_from(p).ok()).unwrap_or(PORT);
            let name: String = v["name"].as_str().unwrap_or_default().chars().take(80).collect();
            if v["product"] != "mozok" || !is_home(&ip) || found.iter().any(|f| f.name == name) {
                continue;
            }
            // Назва краща за адресу: ключ пристрою прив'язаний до неї й переживе зміну IP.
            let by_name = resolve(&name, port).iter().any(|a| a.ip() == IpAddr::V4(ip));
            let host = if by_name { name.to_lowercase() } else { ip.to_string() };
            if let Ok(url) = normalize(&format!("{host}:{port}")) {
                found.push(Server { name, url: url.to_string(), newer: v["shell"].as_u64().unwrap_or(0) > SHELL_API });
            }
        }
    }
    found
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn addresses() {
        let ok = |a: &str| normalize(a).unwrap().to_string();
        assert_eq!(ok("home-pc"), "http://home-pc:8788/");
        assert_eq!(ok(" 192.168.1.5:9000 "), "http://192.168.1.5:9000/");
        assert_eq!(ok("http://192.168.1.5/settings?x=1#y"), "http://192.168.1.5:8788/");
        for bad in ["", "https://home-pc", "ftp://x", "http://", "user@host", "a b"] {
            assert_eq!(normalize(bad).unwrap_err(), "address", "{bad}");
        }
    }

    #[test]
    fn only_home_addresses() {
        assert!(resolve("8.8.8.8", 1).is_empty());
        assert_eq!(resolve("192.168.1.5", 1).len(), 1);
        assert_eq!(probe("8.8.8.8").unwrap_err(), "unreachable");
    }

    #[test]
    fn saved_survives_unknown_and_missing_fields() {
        let s: Saved = serde_json::from_str(r#"{"role":"client","url":"http://a:1/","later":5}"#).unwrap();
        assert_eq!(s.role, Some(Role::Client));
        assert!(!s.start_hidden);
    }
}
