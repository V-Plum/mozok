//! Наглядач (AH-177): оболонка сама запускає ядро дочірнім процесом і тримає його живим.
//!
//! Ядро кладеться у «зв'язку» Windows (Job Object) з правилом «закрити все, коли закрито зв'язку»:
//! усе, що ядро запускає далі (вартовий, служби, хост терміналів, агенти), успадковує зв'язку й
//! зникає разом з оболонкою — сиріт не лишається. Вікно (WebView) у зв'язку не входить: його
//! падіння ядро не зачіпає, наглядач просто перезавантажує сторінку.

use std::net::{SocketAddr, TcpStream};
use std::path::PathBuf;
use std::process::{Child, Command};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::Mutex;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use tauri::{AppHandle, Manager};

const TICK: Duration = Duration::from_secs(2);
/// Сторінка мовчить довше — вважаємо, що вікно впало чи зависло (схована сторінка стукає рідше).
const UI_SILENCE: u64 = 180;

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
            owner_key: crate::owner::new_key(),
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

    fn port_busy() -> bool {
        // Та сама адреса, що й у сторінки (core_info); інша буває лише в тестового екземпляра.
        let url = std::env::var("CC_CORE_URL").unwrap_or_else(|_| crate::DEFAULT_CORE_URL.into());
        let Ok(addr) = url.trim_start_matches("http://").trim_end_matches('/').parse::<SocketAddr>() else { return false };
        TcpStream::connect_timeout(&addr, Duration::from_millis(400)).is_ok()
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

    /// Чи ядро, запущене оболонкою, ще працює; завершене прибирає.
    fn running(&self) -> bool {
        let mut slot = self.child.lock().unwrap();
        if let Some(child) = slot.as_mut() {
            if matches!(child.try_wait(), Ok(None)) {
                return true;
            }
            *slot = None; // ядро завершилось (саме, з помилкою або на прохання сторінки)
        }
        false
    }

    /// Запускає ядро, якщо його немає. Повертає true, якщо щойно запущено.
    fn ensure(&self) -> bool {
        // Порт зайнятий — ядро вже працює поза оболонкою (старий запуск); другого не піднімаємо.
        if Self::port_busy() {
            return false;
        }
        let mut slot = self.child.lock().unwrap();
        *slot = self.spawn();
        slot.is_some()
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
        loop {
            std::thread::sleep(TICK);
            if sup.stopping.load(Ordering::Relaxed) || sup.epoch.load(Ordering::Relaxed) != epoch {
                return;
            }
            // Комп'ютер спав — тиша сторінки нічого не означає, рахуємо заново.
            if last_tick.elapsed() > Duration::from_secs(15) {
                sup.ui_beat();
            }
            last_tick = Instant::now();

            if !sup.running() {
                if wait > 0 {
                    wait -= 1;
                } else if sup.ensure() {
                    // Ядро, що прожило менше хвилини, наступного разу чекає довше (до ~2 хв).
                    delay = if started_at.elapsed() < Duration::from_secs(60) { (delay * 2).clamp(2, 60) } else { 0 };
                    started_at = Instant::now();
                    wait = delay;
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
    use super::CorePlace;
    use std::path::PathBuf;

    #[test]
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
