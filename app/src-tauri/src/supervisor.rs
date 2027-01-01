//! Наглядач (AH-177): оболонка сама запускає ядро дочірнім процесом і тримає його живим.
//!
//! Ядро кладеться у «зв'язку» Windows (Job Object) з правилом «закрити все, коли закрито зв'язку»:
//! усе, що ядро запускає далі (вартовий, служби, хост терміналів, агенти), успадковує зв'язку й
//! зникає разом з оболонкою — сиріт не лишається. Вікно (WebView) у зв'язку не входить: його
//! падіння ядро не зачіпає, наглядач просто перезавантажує сторінку.
//!
//! Чого наглядач не лишає без назви (AH-261): ядро відповідало й замовкло, хоча процес живий (зависло) —
//! перезапускає його; порт ядра тримає чужа програма — не запускає нічого й не віддає їй токен; ядро раз у раз
//! падає на старті (наприклад, після оновлення) — каже про це вікну разом із записом ядра «чому»; ядро нема
//! чим запустити (немає Python чи файлів) — теж каже.
//!
//! Оболонка питає ядро за однією сталою адресою (та сама, що й у сторінки). Ядро, яке за нею жодного разу не
//! відповіло (інший порт у налаштуваннях, HTTP вимкнено), завислим не вважається й не завершується.

use std::io::{Read, Write};
use std::net::{SocketAddr, TcpStream};
use std::path::PathBuf;
use std::process::{Child, Command};
use std::sync::atomic::{AtomicBool, AtomicU32, AtomicU64, Ordering};
use std::sync::Mutex;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use tauri::{AppHandle, Manager};

const TICK: Duration = Duration::from_secs(2);
/// Сторінка мовчить довше — вважаємо, що вікно впало чи зависло (схована сторінка стукає рідше).
const UI_SILENCE: u64 = 180;
/// Скільки ядру дається на запуск, перш ніж його мовчання щось означає.
const STARTUP: Duration = Duration::from_secs(120);
/// Як часто питаємо ядро, чи воно живе (у кроках нагляду), і скільки мовчазних відповідей поспіль — це «зависло».
const PROBE_EVERY: u32 = 5;
const HUNG_PROBES: u32 = 18; // 18 × 10 с = три хвилини повної тиші
/// Стільки швидких падінь поспіль — ядро не запускається, а не «саме перезапускається».
const CRASHES: u32 = 3;
/// Нема чим запустити ядро: наступна спроба — за стільки кроків нагляду (пів хвилини), а не щокроку.
const LAUNCH_RETRY: u32 = 15;
/// Скільки щонайбільше триває одне питання до ядра, хоч би як повільно відповідали.
const PROBE_DEADLINE: Duration = Duration::from_secs(3);
/// Коди виходу ядра (startup.py): порт уже тримає інше ядро Mozok; порт тримає чужа програма.
const EXIT_SECOND: i32 = 3;
const EXIT_PORT: i32 = 4;

/// Що відповіло за адресою ядра.
#[derive(Clone, Copy, PartialEq, Debug)]
pub enum Probe {
    /// Ядро Mozok (каже про себе у /health).
    Mozok,
    /// Щось слухає порт, але це не ядро (або ядро, що зависло). Відповідь «ok» без назви — теж не ядро:
    /// так відповідає безліч чужих служб, а їм токен не належить.
    Other,
    /// Порт ніхто не слухає.
    Silent,
    /// Адресу не розібрати (ім'я замість IP, https): спитати нема як, тож і висновків немає.
    Unknown,
}

/// Лік тиші ядра, запущеного оболонкою. «Зависло» — лише про ядро, яке вже відповідало за цією адресою.
#[derive(Default, Debug, PartialEq)]
pub struct Watch {
    pub answered: bool,
    pub silent: u32,
}

#[derive(Debug, PartialEq, Clone, Copy)]
pub enum Verdict {
    Alive,
    Wait,
    Kill,
}

impl Watch {
    pub fn on_probe(&mut self, p: Probe) -> Verdict {
        match p {
            Probe::Mozok => {
                self.answered = true;
                self.silent = 0;
                Verdict::Alive
            }
            Probe::Unknown => Verdict::Wait,
            Probe::Other | Probe::Silent => {
                if !self.answered {
                    return Verdict::Wait; // ще не відповідало тут жодного разу: може, слухає деінде
                }
                self.silent += 1;
                if self.silent >= HUNG_PROBES {
                    self.silent = 0;
                    Verdict::Kill
                } else {
                    Verdict::Wait
                }
            }
        }
    }
}

/// Що сказати вікну: (проблема, чи видавати токен). `probe` — свіжа відповідь адреси, якщо її питали
/// (питають, коли ядра від оболонки немає або висить «порт зайнятий»).
pub fn shown(problem: &'static str, has_child: bool, probe: Option<Probe>) -> (&'static str, bool) {
    match probe {
        Some(Probe::Mozok) => (if problem == "port" { "" } else { problem }, true), // конфлікту вже немає
        Some(Probe::Other) if !has_child || problem == "port" => ("port", false),
        Some(_) if problem == "port" => ("port", false),
        _ => (problem, true),
    }
}

/// Розбір відповіді на `GET /health`: рядок стану 200 і тіло, де ядро називає себе.
pub fn classify(reply: &str) -> Probe {
    let Some((head, body)) = reply.split_once("\r\n\r\n") else { return Probe::Other };
    let status = head.lines().next().unwrap_or("");
    if !status.starts_with("HTTP/") || status.split_whitespace().nth(1) != Some("200") {
        return Probe::Other;
    }
    let Ok(v) = serde_json::from_str::<serde_json::Value>(body.trim()) else { return Probe::Other };
    if v.get("app").and_then(|a| a.as_str()) == Some("mozok") {
        Probe::Mozok
    } else {
        Probe::Other
    }
}

/// Що робити з ядром, яке завершилось: (проблема для вікна, лічильник швидких падінь).
pub fn after_exit(code: Option<i32>, lived: Duration, crashes: u32) -> (&'static str, u32) {
    match code {
        Some(EXIT_PORT) => ("port", crashes),
        Some(EXIT_SECOND) => ("", crashes), // порт тримає інше ядро Mozok: воно й працює
        Some(0) => ("", crashes),           // завершилось саме й без помилки (перезапуск на прохання): не падіння
        _ if lived < Duration::from_secs(60) => {
            let n = crashes + 1;
            (if n >= CRASHES { "crash" } else { "" }, n)
        }
        _ => ("", 0),
    }
}

#[cfg(windows)]
mod job {
    use std::os::windows::io::AsRawHandle;
    use windows_sys::Win32::Foundation::HANDLE;
    use windows_sys::Win32::System::JobObjects::{
        AssignProcessToJobObject, CreateJobObjectW, JobObjectExtendedLimitInformation,
        SetInformationJobObject, TerminateJobObject, JOBOBJECT_EXTENDED_LIMIT_INFORMATION,
        JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,
    };

    pub struct Job(HANDLE);
    // Дескриптор зв'язки живе весь час роботи оболонки; Windows закриває його разом із процесом.
    unsafe impl Send for Job {}
    unsafe impl Sync for Job {}

    impl Job {
        pub fn new() -> Option<Job> {
            unsafe {
                let h = CreateJobObjectW(std::ptr::null(), std::ptr::null());
                if h.is_null() {
                    return None;
                }
                let mut info: JOBOBJECT_EXTENDED_LIMIT_INFORMATION = std::mem::zeroed();
                info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
                let ok = SetInformationJobObject(
                    h,
                    JobObjectExtendedLimitInformation,
                    &info as *const _ as *const core::ffi::c_void,
                    std::mem::size_of::<JOBOBJECT_EXTENDED_LIMIT_INFORMATION>() as u32,
                );
                if ok == 0 {
                    return None;
                }
                Some(Job(h))
            }
        }

        pub fn assign(&self, child: &std::process::Child) -> bool {
            unsafe { AssignProcessToJobObject(self.0, child.as_raw_handle() as HANDLE) != 0 }
        }
    }

    impl Job {
        pub fn terminate(&self) {
            unsafe { TerminateJobObject(self.0, 0) };
        }
    }

    /// Секунда (unix), коли завантажилась Windows — щоб позначка свідомого виходу не пережила перезавантаження.
    pub fn boot_time() -> u64 {
        let up = unsafe { windows_sys::Win32::System::SystemInformation::GetTickCount64() } / 1000;
        super::now().saturating_sub(up)
    }
}

#[cfg(not(windows))]
mod job {
    pub struct Job;
    impl Job {
        pub fn new() -> Option<Job> {
            None
        }
        pub fn assign(&self, _child: &std::process::Child) -> bool {
            false
        }
        pub fn terminate(&self) {}
    }
    pub fn boot_time() -> u64 {
        0
    }
}

pub fn now() -> u64 {
    SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_secs()).unwrap_or(0)
}

fn marker_path() -> PathBuf {
    crate::mode::home_dir().join("exit.marker")
}

/// Сторож Windows (`--watchdog`) не піднімає Mozok, якщо з нього вийшли свідомо в цьому ж сеансі
/// роботи Windows. Після перезавантаження позначка вже не діє: система запускає Mozok знову.
pub fn exited_on_purpose() -> bool {
    let Ok(text) = std::fs::read_to_string(marker_path()) else { return false };
    let Ok(boot) = text.trim().parse::<u64>() else { return false };
    boot.abs_diff(job::boot_time()) < 120
}

pub fn clear_marker() {
    let _ = std::fs::remove_file(marker_path());
}

pub fn write_marker() {
    let path = marker_path();
    if let Some(dir) = path.parent() {
        let _ = std::fs::create_dir_all(dir);
    }
    let _ = std::fs::write(path, job::boot_time().to_string());
}

pub struct Supervisor {
    job: Option<job::Job>,
    child: Mutex<Option<Child>>,
    stopping: AtomicBool,
    /// Номер запуску нагляду: роль комп'ютера могли змінити туди й назад, живим лишається один потік.
    epoch: AtomicU64,
    ui_alive: AtomicU64,
    core: CorePlace,
    /// Що не так із ядром, якщо це відомо: "" | "port" | "hung" | "crash" | "launch" (AH-261).
    problem: Mutex<&'static str>,
    crashes: AtomicU32,
    /// Ключ власника (AH-253): живе лише в пам'яті оболонки та ядра, на диск не пишеться. Ядро отримує його
    /// через оточення свого процесу й одразу звідти прибирає; сторінці ключа не видають — лише підписи запитів.
    owner_key: String,
}

/// Де ядро, яким Python його запускати й де його дані (AH-159).
#[derive(Clone, Debug, PartialEq)]
pub struct CorePlace {
    pub dir: PathBuf,
    pub python: PathBuf,
    pub data: PathBuf,
    /// Ядро й Python з інсталятора (а не власна тека ядра): лише тоді версія застосунку — це й версія ядра (AH-280).
    pub bundled: bool,
}

impl CorePlace {
    /// Власна тека ядра (`core_dir` у shell.json або MOZOK_CORE_DIR): код, дані й системний Python —
    /// її власника. Інакше — ядро й Python з інсталятора, а дані в профілі користувача.
    pub fn find(own: Option<String>, resources: Option<PathBuf>) -> CorePlace {
        let env = |k: &str| std::env::var(k).ok().filter(|v| !v.is_empty());
        let python = env("MOZOK_PYTHON").map(PathBuf::from);
        if let Some(dir) = env("MOZOK_CORE_DIR").or(own.filter(|d| !d.is_empty())).map(PathBuf::from) {
            return CorePlace {
                python: python.unwrap_or_else(|| "pythonw.exe".into()),
                data: env("MOZOK_DATA").map(PathBuf::from).unwrap_or_else(|| dir.clone()),
                dir,
                bundled: false,
            };
        }
        // Tauri дає шлях із «\\?\\»; cmd і частина програм такої робочої теки не приймають.
        let root = resources
            .map(|p| p.to_str().and_then(|s| s.strip_prefix(r"\\?\")).map(PathBuf::from).unwrap_or(p))
            .unwrap_or_default();
        let data = env("MOZOK_DATA").map(PathBuf::from).unwrap_or_else(|| {
            PathBuf::from(std::env::var("LOCALAPPDATA").unwrap_or_else(|_| ".".into())).join("MozokData")
        });
        CorePlace {
            python: python.unwrap_or_else(|| root.join("python").join("pythonw.exe")),
            dir: root.join("core"),
            data,
            bundled: true,
        }
    }
}

impl Supervisor {
    pub fn new(core: CorePlace) -> Supervisor {
        Supervisor {
            job: job::Job::new(),
            child: Mutex::new(None),
            stopping: AtomicBool::new(false),
            epoch: AtomicU64::new(0),
            ui_alive: AtomicU64::new(0),
            core,
            problem: Mutex::new(""),
            crashes: AtomicU32::new(0),
            owner_key: crate::owner::new_key(),
        }
    }

    /// Що не так із ядром — для вікна: "" (нічого або невідомо), "port", "hung", "crash", "launch".
    pub fn problem(&self) -> &'static str {
        *self.problem.lock().unwrap()
    }

    fn set_problem(&self, p: &'static str) {
        *self.problem.lock().unwrap() = p;
    }

    /// Чи є ядро, запущене саме оболонкою (а не стороннє на тому ж порту).
    pub fn data_dir(&self) -> PathBuf {
        self.core.data.clone()
    }

    pub fn bundled(&self) -> bool {
        self.core.bundled
    }

    pub fn has_child(&self) -> bool {
        self.child.lock().unwrap().is_some()
    }

    /// Запис ядра про останнє падіння (startup.py): «помилка (версія)». Порожньо — запису немає.
    pub fn crash_note(&self) -> String {
        let path = self.core.data.join("state").join("core_crash.json");
        let Ok(text) = std::fs::read_to_string(path) else { return String::new() };
        let Ok(v) = serde_json::from_str::<serde_json::Value>(&text) else { return String::new() };
        let error: String = v.get("error").and_then(|e| e.as_str()).unwrap_or("").chars().take(300).collect();
        let version: String = v.get("version").and_then(|e| e.as_str()).unwrap_or("").chars().take(40).collect();
        if error.is_empty() {
            String::new()
        } else if version.is_empty() {
            error
        } else {
            format!("{error} (Mozok {version})")
        }
    }

    /// Підпис власника для одного запиту вікна (див. owner.rs). Без ключа — порожній рядок.
    pub fn owner_sign(&self, boot: &str, method: &str, target: &str, body: Option<&str>, body_sha: Option<&str>) -> String {
        crate::owner::sign(&self.owner_key, boot, method, target, body, body_sha)
    }

    /// Чи є що запускати: тека ядра на місці. Немає — оболонка працює як раніше, лише вікном.
    pub fn managed(&self) -> bool {
        self.core.dir.join("run.pyw").exists()
    }

    pub fn token_file(&self) -> PathBuf {
        self.core.data.join("state").join("api_token")
    }

    /// Хто відповідає за адресою ядра (тією самою, що й у сторінки; інша буває лише в тестового екземпляра).
    pub fn probe() -> Probe {
        let url = std::env::var("CC_CORE_URL").unwrap_or_else(|_| crate::DEFAULT_CORE_URL.into());
        let Ok(addr) = url.trim_start_matches("http://").trim_end_matches('/').parse::<SocketAddr>() else { return Probe::Unknown };
        Self::probe_at(addr)
    }

    /// Питає `GET /health` за адресою. Усе разом — не довше PROBE_DEADLINE, хоч би як повільно крапала відповідь.
    pub fn probe_at(addr: SocketAddr) -> Probe {
        let deadline = Instant::now() + PROBE_DEADLINE;
        let Ok(mut s) = TcpStream::connect_timeout(&addr, Duration::from_millis(400)) else { return Probe::Silent };
        let _ = s.set_write_timeout(Some(Duration::from_secs(1)));
        if s.write_all(format!("GET /health HTTP/1.0\r\nHost: {addr}\r\nConnection: close\r\n\r\n").as_bytes()).is_err() {
            return Probe::Other;
        }
        let (mut buf, mut chunk) = (Vec::new(), [0u8; 2048]);
        while buf.len() < 8192 {
            let left = deadline.saturating_duration_since(Instant::now());
            if left.is_zero() || s.set_read_timeout(Some(left)).is_err() {
                break;
            }
            match s.read(&mut chunk) {
                Ok(0) | Err(_) => break,
                Ok(n) => buf.extend_from_slice(&chunk[..n]),
            }
        }
        classify(&String::from_utf8_lossy(&buf))
    }

    fn spawn(&self) -> Option<Child> {
        let _ = std::fs::create_dir_all(&self.core.data);
        let mut cmd = Command::new(&self.core.python);
        cmd.arg(self.core.dir.join("run.pyw")).current_dir(&self.core.data);
        cmd.env("MOZOK_DATA", &self.core.data);
        cmd.env_remove("PYTHONPATH").env_remove("PYTHONHOME");
        cmd.env("MOZOK_SHELL_PID", std::process::id().to_string());
        cmd.env("MOZOK_JOB", "1"); // ядро у зв'язці: хост терміналів не намагається з неї вийти
        if !self.owner_key.is_empty() {
            cmd.env("MOZOK_OWNER_KEY", &self.owner_key);
        }
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            cmd.creation_flags(0x0800_0000); // CREATE_NO_WINDOW
        }
        let child = cmd.spawn().ok()?;
        if let Some(job) = &self.job {
            job.assign(&child);
        }
        Some(child)
    }

    /// Ядро, запущене оболонкою: ще працює; щойно завершилось (з кодом); його немає. Завершене прибирає.
    fn child_state(&self) -> ChildState {
        let mut slot = self.child.lock().unwrap();
        let Some(child) = slot.as_mut() else { return ChildState::Absent };
        match child.try_wait() {
            Ok(None) => ChildState::Running,
            Ok(Some(status)) => {
                *slot = None; // ядро завершилось (саме, з помилкою або на прохання сторінки)
                ChildState::Exited(status.code())
            }
            Err(_) => {
                *slot = None;
                ChildState::Exited(None)
            }
        }
    }

    /// Ядро не відповідає, хоча процес живий: завершуємо його — наступний крок нагляду запустить нове.
    fn kill_hung(&self) {
        if let Some(child) = self.child.lock().unwrap().as_mut() {
            let _ = child.kill();
        }
    }

    /// Запускає ядро, якщо його немає й порт вільний.
    fn ensure(&self) -> Ensured {
        match Self::probe() {
            // Ядро вже працює поза оболонкою (старий запуск); другого не піднімаємо.
            Probe::Mozok => return Ensured::External,
            // Порт тримає чужа програма: ядро там не стане, а токен їй віддавати не можна.
            Probe::Other => return Ensured::Foreign,
            Probe::Silent | Probe::Unknown => {}
        }
        let mut slot = self.child.lock().unwrap();
        *slot = self.spawn();
        if slot.is_some() { Ensured::Started } else { Ensured::Failed }
    }

    pub fn ui_beat(&self) {
        self.ui_alive.store(now(), Ordering::Relaxed);
    }

    /// Свідомий вихід: позначка для сторожа, очікування ядра (сторінка вже попросила його завершитись).
    pub fn shutdown(&self, deliberate: bool) {
        self.stopping.store(true, Ordering::Relaxed);
        if deliberate {
            write_marker();
        }
        let deadline = Instant::now() + Duration::from_secs(8);
        let mut slot = self.child.lock().unwrap();
        if let Some(child) = slot.as_mut() {
            while Instant::now() < deadline {
                if !matches!(child.try_wait(), Ok(None)) {
                    break;
                }
                std::thread::sleep(Duration::from_millis(200));
            }
            let _ = child.kill(); // не встигло саме — решту зв'язки Windows закриє разом з оболонкою
        }
    }
}

enum ChildState {
    Running,
    Exited(Option<i32>),
    Absent,
}

enum Ensured {
    Started,
    External,
    Foreign,
    Failed,
}

impl Supervisor {
    /// Комп'ютер більше не сервер: оболонка живе далі, а все запущене ядром (служби, агенти) — ні.
    pub fn release(&self) {
        self.shutdown(false);
        if let Some(job) = &self.job {
            job.terminate();
        }
    }
}

/// Потік нагляду: тримає ядро живим і перезавантажує сторінку, якщо вікно замовкло.
pub fn start(app: AppHandle) {
    std::thread::spawn(move || {
        let sup = app.state::<Supervisor>();
        if !sup.managed() {
            return;
        }
        let epoch = sup.epoch.fetch_add(1, Ordering::Relaxed) + 1;
        sup.stopping.store(false, Ordering::Relaxed);
        let mut delay = 0u32; // кроків до наступної спроби запуску (наростає, якщо ядро не тримається)
        let mut wait = 0u32;
        let mut started_at = Instant::now();
        let mut last_tick = Instant::now();
        let mut ticks = 0u32;
        let mut watch = Watch::default(); // тиша ядра, яке вже відповідало
        let mut confirmed = false;
        loop {
            std::thread::sleep(TICK);
            if sup.stopping.load(Ordering::Relaxed) || sup.epoch.load(Ordering::Relaxed) != epoch {
                return;
            }
            // Комп'ютер спав — тиша сторінки нічого не означає, рахуємо заново.
            if last_tick.elapsed() > Duration::from_secs(15) {
                sup.ui_beat();
                watch.silent = 0;
            }
            last_tick = Instant::now();

            ticks = ticks.wrapping_add(1);
            match sup.child_state() {
                ChildState::Running => {
                    // Процес живий — це ще не «працює»: питаємо саме ядро. Комп'ютер, що спав, тишею не вважається.
                    // Доки висить якась проблема, питаємо й під час запуску: щойно ядро відповіло — її знято.
                    let settled = started_at.elapsed() > STARTUP;
                    if ticks % PROBE_EVERY == 0 && (settled || !sup.problem().is_empty()) {
                        let mut seen = Watch { answered: watch.answered, silent: watch.silent };
                        match seen.on_probe(Supervisor::probe()) {
                            Verdict::Alive => {
                                watch = seen;
                                // Ядро, що відповіло й одразу впало, — усе ще «не запускається»: лік падінь
                                // скидаємо лише після часу на запуск, і позначку «crash» доти не знімаємо.
                                if settled {
                                    sup.crashes.store(0, Ordering::Relaxed);
                                    sup.set_problem("");
                                    if !confirmed {
                                        // оновлення вдалось: ядро цієї версії відпрацювало час на запуск і відповіло (AH-280)
                                        // запис не зберігся — спробуємо за наступним разом, коли ядро відповість
                                        confirmed = crate::rollback::confirm(&sup.core.data, &app.package_info().version.to_string());
                                    }
                                } else if sup.problem() != "crash" {
                                    sup.set_problem("");
                                }
                            }
                            // Тишу рахуємо лише після часу на запуск.
                            Verdict::Wait if settled => watch = seen,
                            Verdict::Wait => {}
                            Verdict::Kill if settled => {
                                watch = seen;
                                sup.set_problem("hung");
                                sup.kill_hung();
                            }
                            Verdict::Kill => {}
                        }
                    }
                }
                ChildState::Exited(code) => {
                    watch = Watch::default();
                    let (problem, crashes) = after_exit(code, started_at.elapsed(), sup.crashes.load(Ordering::Relaxed));
                    sup.crashes.store(crashes, Ordering::Relaxed);
                    if !problem.is_empty() || sup.problem() != "hung" {
                        sup.set_problem(problem); // «зависло» тримається, доки нове ядро не відповість
                    }
                }
                ChildState::Absent => {
                    if wait > 0 {
                        wait -= 1;
                    } else {
                        match sup.ensure() {
                            Ensured::Started => {
                                // Ядро, що прожило менше хвилини, наступного разу чекає довше (до ~2 хв).
                                delay = if started_at.elapsed() < Duration::from_secs(60) { (delay * 2).clamp(2, 60) } else { 0 };
                                started_at = Instant::now();
                                wait = delay;
                                watch = Watch::default();
                                if sup.problem() == "launch" {
                                    sup.set_problem("");
                                }
                            }
                            Ensured::External => sup.set_problem(""),
                            Ensured::Foreign => sup.set_problem("port"),
                            // Немає Python чи файлів ядра (не встановилось, прибрав антивірус): кажемо й пробуємо рідше.
                            Ensured::Failed => {
                                sup.set_problem("launch");
                                wait = LAUNCH_RETRY;
                            }
                        }
                    }
                }
            }

            let beat = sup.ui_alive.load(Ordering::Relaxed);
            if beat != 0 && now().saturating_sub(beat) > UI_SILENCE {
                sup.ui_beat();
                if let Some(w) = app.get_webview_window("main") {
                    if let Ok(url) = w.url() {
                        let _ = w.navigate(url);
                    }
                }
            }
        }
    });
}

#[cfg(test)]
mod tests {
    use super::{after_exit, classify, shown, CorePlace, Probe, Supervisor, Verdict, Watch, CRASHES, EXIT_PORT, EXIT_SECOND, HUNG_PROBES, PROBE_DEADLINE};
    use std::io::{Read, Write};
    use std::net::TcpListener;
    use std::path::PathBuf;
    use std::time::Duration;

    #[test]
    fn health_reply() {
        let ok = |body: &str| format!("HTTP/1.1 200 OK\r\ncontent-type: application/json\r\n\r\n{body}");
        assert_eq!(classify(&ok(r#"{"status":"ok","app":"mozok"}"#)), Probe::Mozok);
        assert_eq!(classify(&ok(r#"{"status": "ok"}"#)), Probe::Other); // так відповідає безліч чужих служб
        assert_eq!(classify(&ok(r#"{"status":"ok","app":"other"}"#)), Probe::Other);
        assert_eq!(classify(&ok("<html>router</html>")), Probe::Other);
        assert_eq!(classify(&ok(r#"["mozok"]"#)), Probe::Other);
        assert_eq!(classify("HTTP/1.1 404 Not Found\r\n\r\n{\"status\":\"ok\",\"app\":\"mozok\"}"), Probe::Other);
        assert_eq!(classify("HTTP/1.1 200 OK\r\n"), Probe::Other); // відповідь обірвалась
        assert_eq!(classify(""), Probe::Other); // з'єднання є, відповіді немає — так виглядає й зависле ядро
        assert_eq!(classify("SSH-2.0-OpenSSH\r\n\r\n"), Probe::Other);
    }

    #[test]
    fn hung_only_after_an_answer() {
        // Ядро слухає деінде (інший порт, HTTP вимкнено) або адресу не розібрати: скільки б не мовчало — не чіпаємо.
        let mut w = Watch::default();
        for p in [Probe::Silent, Probe::Other, Probe::Unknown] {
            for _ in 0..HUNG_PROBES * 5 {
                assert_eq!(w.on_probe(p), Verdict::Wait);
            }
        }
        // Відповіло, потім замовкло: рівно HUNG_PROBES мовчань поспіль — зависло.
        assert_eq!(w.on_probe(Probe::Mozok), Verdict::Alive);
        for _ in 0..HUNG_PROBES - 1 {
            assert_eq!(w.on_probe(Probe::Silent), Verdict::Wait);
        }
        assert_eq!(w.on_probe(Probe::Mozok), Verdict::Alive); // одна відповідь — лік з нуля
        for _ in 0..HUNG_PROBES - 1 {
            assert_eq!(w.on_probe(Probe::Other), Verdict::Wait);
        }
        assert_eq!(w.on_probe(Probe::Unknown), Verdict::Wait); // «не знаю» тишею не рахується
        assert_eq!(w.on_probe(Probe::Silent), Verdict::Kill);
        assert_eq!(w, Watch { answered: true, silent: 0 });
    }

    #[test]
    fn what_the_window_is_told() {
        // Ядра від оболонки немає, порт відповідає не як ядро: чужа програма, токен не видаємо.
        assert_eq!(shown("", false, Some(Probe::Other)), ("port", false));
        assert_eq!(shown("crash", false, Some(Probe::Other)), ("port", false));
        // «Порт зайнятий» знімається тієї ж миті, коли там відповідає Mozok, і токен знову видається.
        assert_eq!(shown("port", true, Some(Probe::Mozok)), ("", true));
        assert_eq!(shown("port", false, Some(Probe::Mozok)), ("", true));
        // Доки конфлікт не знято — токен не видаємо, навіть якщо нове ядро вже запускається.
        assert_eq!(shown("port", true, Some(Probe::Other)), ("port", false));
        assert_eq!(shown("port", true, Some(Probe::Silent)), ("port", false));
        assert_eq!(shown("port", false, Some(Probe::Unknown)), ("port", false));
        // Звичайні стани: ядро від оболонки є (не питали) або порт просто мовчить.
        assert_eq!(shown("", true, None), ("", true));
        assert_eq!(shown("hung", true, None), ("hung", true));
        assert_eq!(shown("crash", false, Some(Probe::Silent)), ("crash", true));
        assert_eq!(shown("launch", false, Some(Probe::Silent)), ("launch", true));
    }

    #[test]
    fn probe_on_real_sockets() {
        let serve = |reply: &'static str, drip: bool| {
            let l = TcpListener::bind("127.0.0.1:0").unwrap();
            let addr = l.local_addr().unwrap();
            std::thread::spawn(move || {
                if let Ok((mut s, _)) = l.accept() {
                    let mut buf = [0u8; 512];
                    let _ = s.read(&mut buf);
                    if drip {
                        for b in reply.as_bytes() {
                            if s.write_all(&[*b]).is_err() {
                                break;
                            }
                            std::thread::sleep(Duration::from_millis(400));
                        }
                    } else {
                        let _ = s.write_all(reply.as_bytes());
                    }
                }
            });
            addr
        };
        let ours = "HTTP/1.1 200 OK\r\nconnection: close\r\n\r\n{\"status\":\"ok\",\"app\":\"mozok\"}";
        assert_eq!(Supervisor::probe_at(serve(ours, false)), Probe::Mozok);
        assert_eq!(Supervisor::probe_at(serve("HTTP/1.1 200 OK\r\n\r\n{\"status\":\"ok\"}", false)), Probe::Other);
        assert_eq!(Supervisor::probe_at(serve("", false)), Probe::Other); // прийняло й мовчки закрило
        // Відповідь по байту на 400 мс тривала б хвилину: питання обривається на межі.
        let t = std::time::Instant::now();
        assert_eq!(Supervisor::probe_at(serve(ours, true)), Probe::Other);
        assert!(t.elapsed() < PROBE_DEADLINE + Duration::from_secs(1));
        // Порт, який щойно звільнили: ніхто не слухає.
        let free = TcpListener::bind("127.0.0.1:0").unwrap().local_addr().unwrap();
        assert_eq!(Supervisor::probe_at(free), Probe::Silent);
    }

    #[test]
    fn core_exit() {
        let (short, long) = (Duration::from_secs(5), Duration::from_secs(600));
        assert_eq!(after_exit(Some(EXIT_PORT), short, 0), ("port", 0));
        assert_eq!(after_exit(Some(EXIT_SECOND), short, 2), ("", 2));
        assert_eq!(after_exit(Some(1), short, 0), ("", 1)); // одне швидке падіння — ще не вирок
        assert_eq!(after_exit(Some(1), short, CRASHES - 1), ("crash", CRASHES));
        assert_eq!(after_exit(None, short, CRASHES), ("crash", CRASHES + 1));
        assert_eq!(after_exit(Some(0), long, CRASHES), ("", CRASHES)); // вихід без помилки лік не чіпає
        assert_eq!(after_exit(Some(0), short, CRASHES - 1), ("", CRASHES - 1)); // три швидкі перезапуски на прохання — не «не запускається»
        assert_eq!(after_exit(Some(1), long, 1), ("", 0));
    }

    #[test]
    #[cfg(windows)] // на Linux вікно ядра не запускає, а шляхи тут віндовські
    fn core_place() {
        let own = CorePlace::find(Some(r"D:\House\core".into()), Some(r"C:\App".into()));
        assert_eq!(own.dir, PathBuf::from(r"D:\House\core"));
        assert_eq!(own.data, own.dir);
        assert_eq!(own.python, PathBuf::from("pythonw.exe"));
        let bundled = CorePlace::find(Some(String::new()), Some(r"C:\App".into()));
        assert_eq!(bundled.dir, PathBuf::from(r"C:\App\core"));
        assert_eq!(bundled.python, PathBuf::from(r"C:\App\python\pythonw.exe"));
        assert!(bundled.data.ends_with("MozokData"));
        let long = CorePlace::find(None, Some(r"\\?\C:\App".into()));
        assert_eq!(long.dir, PathBuf::from(r"C:\App\core"));
    }
}
