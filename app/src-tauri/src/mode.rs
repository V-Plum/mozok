//! Роль цього комп'ютера (AH-185): «сервер» веде дім сам, «клієнт» лише показує Mozok із сервера в
//! тій самій мережі. Клієнт не запускає ні ядра, ні служб, ні агентів.
//!
//! Вікно клієнта відкриває сторінку, яку роздає сам сервер, тож інтерфейс завжди тієї ж версії, що й
//! ядро, а ключ пристрою (cookie) лежить у профілі WebView2. Сторінка сервера отримує від оболонки
//! лише вузький перелік команд (REMOTE): трей, вікно, автозапуск, підписані оновлення.

use std::net::{IpAddr, Ipv4Addr, SocketAddr, ToSocketAddrs, UdpSocket};
use std::collections::HashMap;
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::Mutex;
use std::time::{Duration, Instant};

use base64::Engine;
use base64::engine::general_purpose::STANDARD as B64;
use serde::{Deserialize, Serialize};
use tauri::{ipc::CapabilityBuilder, AppHandle, Manager, Url};

use crate::pin;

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
    #[cfg(not(target_os = "linux"))]      // там вікно оновлює `mozok update` (renew.rs)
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
    /// Кореневий сертифікат сервера (DER, base64), якому довіряє цей клієнт (AH-187); порожньо — сервер без шифрування.
    #[serde(skip_serializing_if = "String::is_empty")]
    ca: String,
    /// Власна тека ядра замість вбудованого (розробка, дім із власними скриптами).
    #[serde(skip_serializing_if = "String::is_empty")]
    core_dir: String,
}

/// Тека стану оболонки. Змінна потрібна для другого, тестового екземпляра.
pub fn home_dir() -> PathBuf {
    if let Ok(dir) = std::env::var("MOZOK_HOME") {
        return PathBuf::from(dir);
    }
    #[cfg(windows)]
    return PathBuf::from(std::env::var("LOCALAPPDATA").unwrap_or_else(|_| ".".into())).join("Mozok");
    #[cfg(not(windows))]
    user_data(std::env::var("XDG_DATA_HOME").ok(), std::env::var("HOME").ok())
}

/// Тека застосунку в домі людини за правилами XDG: відносний шлях у змінній не враховується.
#[cfg(any(not(windows), test))]
fn user_data(xdg: Option<String>, home: Option<String>) -> PathBuf {
    xdg.filter(|d| d.starts_with('/'))
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from(home.unwrap_or_else(|| "/".into())).join(".local/share"))
        .join("mozok-desktop")
}

/// Чи може ця оболонка сама вести дім. У Linux ядром керує systemd, а вікно — завжди клієнт (AH-322).
pub const SERVES: bool = cfg!(windows);

pub struct Mode {
    saved: Mutex<Saved>,
    /// Адреса власної сторінки застосунку: сюди вікно повертається, коли сервер зник.
    home: Mutex<Option<Url>>,
    /// Номер режиму: зміна ролі зупиняє потік нагляду попереднього.
    epoch: AtomicU64,
    beat: AtomicU64,
    fresh: AtomicBool,
    /// Корені серверів, з якими щойно знайомились: адреса → сертифікат. Сторінка бачить лише короткий ключ.
    met: Mutex<HashMap<String, Vec<u8>>>,
    /// Нинішній сертифікат сервера, якому довіряємо: сервер міняє його разом зі своїми адресами, і WebKitGTK має знати новий.
    leaf: Mutex<Vec<u8>>,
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
            met: Mutex::new(HashMap::new()),
            leaf: Mutex::new(Vec::new()),
        }
    }

    /// Сертифікат, з яким сервер відповів востаннє: підписаний запам'ятованим коренем, тож вікно може його прийняти.
    #[cfg(target_os = "linux")]
    pub fn leaf(&self) -> Vec<u8> {
        self.leaf.lock().unwrap().clone()
    }

    pub fn core_dir(&self) -> Option<String> {
        Some(self.saved.lock().unwrap().core_dir.clone())
    }

    /// Сервер, якому довіряє клієнт: (його адреса, кореневий сертифікат).
    pub fn trusted(&self) -> Option<(Url, Vec<u8>)> {
        let s = self.saved.lock().unwrap();
        if s.role != Some(Role::Client) || s.ca.is_empty() {
            return None;
        }
        Some((Url::parse(&s.url).ok()?, B64.decode(&s.ca).ok()?))
    }

    pub fn is_client(&self) -> bool {
        self.saved.lock().unwrap().role == Some(Role::Client)
    }

    pub fn is_server(&self) -> bool {
        SERVES && self.saved.lock().unwrap().role == Some(Role::Server)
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
    start_hidden: bool,
    /// Служба на цьому ж комп'ютері; null — тут її не буває (Windows).
    here: Option<crate::here::HereInfo>,
}

fn device_name() -> String {
    if cfg!(windows) {
        return std::env::var("COMPUTERNAME").unwrap_or_default();
    }
    std::fs::read_to_string("/proc/sys/kernel/hostname").unwrap_or_default().trim().to_string()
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
        core: SERVES && app.state::<crate::supervisor::Supervisor>().managed(),
        quiet: intent.hidden || (s.start_hidden && intent.page.is_none() && intent.action.is_none()),
        look: s.look.clone(),
        start_hidden: s.start_hidden,
        here: crate::here::info(),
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
/// key — короткий ключ сервера, який бачила людина: запам'ятовуємо саме той сертифікат, а не будь-який новіший.
pub fn set_role(app: &AppHandle, role: Role, url: String, name: String, key: String) -> Result<(), String> {
    if role == Role::Server && !SERVES {
        return Err("role".into());
    }
    let mode = app.state::<Mode>();
    let (url, ca) = if role == Role::Client {
        let url = normalize(&url)?;
        let ca = if url.scheme() == "https" { mode.met(&url, &key).ok_or("key")? } else { Vec::new() };
        (url.to_string(), B64.encode(ca))
    } else {
        (String::new(), String::new())
    };
    {
        let mut s = mode.saved.lock().unwrap();
        let next = Saved { role: Some(role), url, ca, name: name.chars().take(80).collect(), ..s.clone() };
        mode.store(&next).map_err(|_| "save".to_string())?;
        *s = next;
    }
    mode.leaf.lock().unwrap().clear(); // сертифікат попереднього сервера новому не личить
    crate::webview::forget(app);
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
    open_at(app, None)
}

/// Власник щойно назвав пароль адміністратора (here.rs): довіритись службі на цьому комп'ютері й відкрити її посилання.
/// ca — відбиток SHA-256 її кореневого сертифіката, названий тим самим каналом root: звіряти очима нема чого.
pub fn enter(app: &AppHandle, address: &str, ca: &str, secret: &str) -> Result<(), String> {
    let url = normalize(address)?;
    if url.scheme() != "https" || url.host_str() != Some("127.0.0.1") {
        return Err("address".into());
    }
    let mode = app.state::<Mode>();
    let server = mode.probe(url.as_str(), true)?;
    let met = mode.met(&url, &server.key).ok_or("key")?;
    if !pin::same(&met, ca) {
        return Err("key".into());
    }
    set_role(app, Role::Client, url.to_string(), server.name, server.key)?;
    mode.probe(url.as_str(), false)?;      // тепер уже за запам'ятованим коренем: вікно дізнається нинішній сертифікат
    open_at(app, Some(secret))
}

fn open_at(app: &AppHandle, owner: Option<&str>) -> Result<(), String> {
    let mode = app.state::<Mode>();
    let url = {
        let s = mode.saved.lock().unwrap();
        if s.role != Some(Role::Client) {
            return Err("role".into());
        }
        normalize(&s.url)?
    };
    crate::webview::accept(app);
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
    let mut url = url;
    url.set_fragment(owner.map(|s| format!("owner={s}")).as_deref());
    w.navigate(url).map_err(|e| e.to_string())
}

/// Нагляд клієнта: сторінка сервера мовчить — вікно повертається на екран з'єднання.
pub fn watch(app: AppHandle) {
    let epoch = app.state::<Mode>().epoch.fetch_add(1, Ordering::Relaxed) + 1;
    crate::set_connected(&app, false);
    std::thread::spawn(move || {
        let mode = app.state::<Mode>();
        let mut last = Instant::now();
        let mut round = 0u32;
        let mut lost = 0u32;
        loop {
            std::thread::sleep(Duration::from_secs(2));
            if mode.epoch.load(Ordering::Relaxed) != epoch {
                return;
            }
            crate::renew::when_hidden(&app);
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
                continue;
            }
            // Сторінка жива, але до сервера вже не дійде: у нього новий сертифікат або він більше не приймає http.
            // Сама вона показувала б «не відповідає» без кінця; екран з'єднання пояснить або перейде на https.
            round += 1;
            // Двічі поспіль: одна обірвана чи підроблена відповідь не варта відкритої сторінки.
            if beat != 0 && round % 15 == 0 {
                lost = if mode.lost_trust() { lost + 1 } else { 0 };
                crate::webview::accept(&app);
                last = Instant::now(); // перевірка могла тривати довго — це не сон комп'ютера
                if lost >= 2 && mode.epoch.load(Ordering::Relaxed) == epoch {
                    lost = 0;
                    go_home(&app, false);
                }
            }
        }
    });
}

// ---- адреса, знайомство й пошук ----

/// «home-pc», «192.168.1.5:8788», «http://…», «https://…» → схема://хост:порт/. Без схеми — https; лише корінь.
fn normalize(address: &str) -> Result<Url, String> {
    let text = address.trim();
    let bad = || "address".to_string();
    let full = if text.contains("://") { text.to_string() } else { format!("https://{text}") };
    let mut url = Url::parse(&full).map_err(|_| bad())?;
    if !matches!(url.scheme(), "http" | "https") || url.host_str().is_none_or(str::is_empty) || !url.username().is_empty() {
        return Err(bad());
    }
    // Типовий порт схеми (80, 443) парсер вважає типовим прибирає; Mozok на ньому не живе, тож без порту — наш типовий.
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
    /// Короткий ключ сервера для звірки людиною; порожньо — сервер без шифрування.
    key: String,
    /// Сервер новіший за цю оболонку: спершу оновити клієнт.
    newer: bool,
    /// Чи приймає сервер з'єднання без шифрування.
    plain: bool,
}

fn greet(raw: &[u8], url: &Url, key: String) -> Result<Server, String> {
    let text = String::from_utf8_lossy(raw);
    let v: serde_json::Value = text
        .split_once("\r\n\r\n")
        .and_then(|(_, body)| serde_json::from_str(body).ok())
        .unwrap_or_default();
    if v["product"] != "mozok" {
        return Err("other".into());
    }
    Ok(Server {
        name: v["name"].as_str().or(url.host_str()).unwrap_or_default().chars().take(80).collect(),
        url: url.to_string(),
        key,
        newer: v["shell"].as_u64().unwrap_or(0) > SHELL_API,
        plain: v["plain"] != false,
    })
}

/// GET /api/v1/web/hello: чи справді за адресою Mozok і який у нього кореневий сертифікат. Завжди починаємо з
/// шифрованого каналу; без нього — лише коли адресу не названо як https і сервер шифрування не вміє (старіша версія).
/// Помилка — код: address, unreachable, other, key (сертифікат не той, якому довіряли), clock, plain (адресу названо як
/// https, а сервер відповідає без шифрування: на ньому повернули старішу версію або відповідає не він).
pub fn probe(address: &str, trusted: Option<(Url, Vec<u8>)>) -> Result<(Server, Option<pin::Seen>), String> {
    let text = address.trim();
    let named_https = text.to_ascii_lowercase().starts_with("https://");
    let mut url = normalize(address)?;
    let (host, port) = (url.host_str().unwrap_or_default().to_string(), url.port().unwrap_or(PORT));
    let addr = *resolve(&host, port).first().ok_or("unreachable")?;
    let request = format!("GET /api/v1/web/hello HTTP/1.1\r\nHost: {host}:{port}\r\nConnection: close\r\n\r\n");
    let _ = url.set_scheme("https");
    let ca = trusted.filter(|(u, _)| *u == url).map(|(_, ca)| ca);
    match pin::secure(&addr, &host, &request, ca) {
        Ok((raw, seen)) => Ok((greet(&raw, &url, pin::short(&seen.ca))?, Some(seen))),
        Err(pin::Fail::Cert(pin::Bad::Clock)) => Err("clock".into()),
        Err(pin::Fail::Cert(pin::Bad::Key)) => Err("key".into()),
        Err(pin::Fail::NotTls | pin::Fail::Cut) if !named_https => {
            let _ = url.set_scheme("http");
            let raw = pin::plain(&addr, &request).map_err(|_| "unreachable")?;
            Ok((greet(&raw, &url, String::new())?, None))
        }
        Err(pin::Fail::NotTls) => Err("plain".into()),
        Err(_) => Err("unreachable".into()),
    }
}

impl Mode {
    /// Знайомство з сервером. fresh — людина під'єднується заново: запам'ятаний сертифікат не питаємо, вона звірить новий ключ.
    pub fn probe(&self, address: &str, fresh: bool) -> Result<Server, String> {
        let (server, seen) = probe(address, if fresh { None } else { self.trusted() })?;
        if let Some(seen) = seen {
            if self.trusted().is_some_and(|(url, ca)| url.as_str() == server.url && ca == seen.ca) {
                *self.leaf.lock().unwrap() = seen.leaf;
            }
            self.met.lock().unwrap().insert(server.url.clone(), seen.ca);
        }
        Ok(server)
    }

    fn lost_trust(&self) -> bool {
        let url = self.saved.lock().unwrap().url.clone();
        match self.probe(&url, false) {
            Err(why) => why == "key" || why == "plain",
            Ok(s) => s.url != url && !s.plain,
        }
    }

    fn met(&self, url: &Url, key: &str) -> Option<Vec<u8>> {
        self.met.lock().unwrap().get(url.as_str()).filter(|ca| pin::short(ca) == key).cloned()
    }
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
            // Ключ сервера тут іще невідомий: його дає лише знайомство (probe), а відповідь на пошук підробити легко.
            let scheme = if v["tls"] == true { "https" } else { "http" };
            if let Ok(url) = normalize(&format!("{scheme}://{host}:{port}")) {
                found.push(Server { name, url: url.to_string(), key: String::new(), newer: v["shell"].as_u64().unwrap_or(0) > SHELL_API, plain: true });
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
        assert_eq!(ok("home-pc"), "https://home-pc:8788/");
        assert_eq!(ok("https://home-pc"), "https://home-pc:8788/");
        assert_eq!(ok("https://home-pc:443"), "https://home-pc:8788/");
        assert_eq!(ok(" 192.168.1.5:9000 "), "https://192.168.1.5:9000/");
        assert_eq!(ok("http://192.168.1.5/settings?x=1#y"), "http://192.168.1.5:8788/");
        for bad in ["", "ftp://x", "http://", "user@host", "a b"] {
            assert_eq!(normalize(bad).unwrap_err(), "address", "{bad}");
        }
    }

    /// Старіше ядро: на рукостискання TLS відповідає 400, на звичайний запит — знайомством.
    fn old_server(times: usize) -> u16 {
        use std::io::{Read, Write};
        let l = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
        let port = l.local_addr().unwrap().port();
        std::thread::spawn(move || {
            for s in l.incoming().take(times) {
                let mut s = s.unwrap();
                let mut b = [0u8; 2048];
                let n = s.read(&mut b).unwrap_or(0);
                let body = r#"{"product":"mozok","name":"old","shell":1}"#;
                let _ = if b[..n].starts_with(b"GET") {
                    s.write_all(format!("HTTP/1.1 200 OK\r\ncontent-length: {}\r\n\r\n{body}", body.len()).as_bytes())
                } else {
                    s.write_all(b"HTTP/1.1 400 Bad Request\r\ncontent-length: 0\r\n\r\n")
                };
            }
        });
        port
    }

    #[test]
    fn a_server_without_encryption_is_never_a_silent_downgrade() {
        let port = old_server(3);
        let (s, seen) = probe(&format!("127.0.0.1:{port}"), None).unwrap();
        assert!(s.url.starts_with("http://") && s.key.is_empty() && seen.is_none() && s.plain && s.name == "old");
        let port = old_server(1);
        assert_eq!(probe(&format!("https://127.0.0.1:{port}"), None).unwrap_err(), "plain");
        // Обірване рукостискання — збій, а не «сервер більше не шифрує».
        let l = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
        let port = l.local_addr().unwrap().port();
        std::thread::spawn(move || drop(l.accept()));
        assert_eq!(probe(&format!("https://127.0.0.1:{port}"), None).unwrap_err(), "unreachable");
    }

    #[test]
    fn only_home_addresses() {
        assert!(resolve("8.8.8.8", 1).is_empty());
        assert_eq!(resolve("192.168.1.5", 1).len(), 1);
        assert_eq!(probe("8.8.8.8", None).unwrap_err(), "unreachable");
    }

    #[test]
    fn state_lies_in_the_persons_own_folder() {
        let at = |xdg: Option<&str>, home: &str| user_data(xdg.map(Into::into), Some(home.into())).to_string_lossy().replace('\\', "/");
        assert_eq!(at(None, "/home/a"), "/home/a/.local/share/mozok-desktop");
        assert_eq!(at(Some("/data/a"), "/home/a"), "/data/a/mozok-desktop");
        assert_eq!(at(Some("here"), "/home/a"), "/home/a/.local/share/mozok-desktop");
        assert_eq!(at(Some(""), "/home/a"), "/home/a/.local/share/mozok-desktop");
    }

    #[test]
    fn saved_survives_unknown_and_missing_fields() {
        let s: Saved = serde_json::from_str(r#"{"role":"client","url":"http://a:1/","later":5}"#).unwrap();
        assert_eq!(s.role, Some(Role::Client));
        assert!(!s.start_hidden && s.ca.is_empty());
        assert!(!serde_json::to_string(&s).unwrap().contains("\"ca\""));
    }

    #[test]
    fn the_trusted_server_is_remembered_by_the_key_the_person_saw() {
        let ca = pin::from_pem(include_str!("../testdata/ca.pem")).unwrap();
        let m = Mode {
            saved: Mutex::new(Saved { role: Some(Role::Client), url: "https://home-pc:8788/".into(), ca: B64.encode(&ca), ..Default::default() }),
            home: Mutex::new(None),
            epoch: AtomicU64::new(0),
            beat: AtomicU64::new(0),
            fresh: AtomicBool::new(false),
            met: Mutex::new(HashMap::new()),
            leaf: Mutex::new(Vec::new()),
        };
        let url = normalize("home-pc").unwrap();
        assert_eq!(m.trusted().unwrap(), (url.clone(), ca.clone()));
        m.met.lock().unwrap().insert(url.to_string(), ca.clone());
        assert_eq!(m.met(&url, &pin::short(&ca)), Some(ca));
        assert_eq!(m.met(&url, "0000 0000 0000 0000 0000"), None);
        assert_eq!(m.met(&normalize("other-pc").unwrap(), ""), None);
        m.saved.lock().unwrap().role = Some(Role::Server);
        assert!(m.trusted().is_none());
    }
}
