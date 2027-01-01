//! Оболонка: вікно, трей, один екземпляр і відомості про ядро для інтерфейсу.
//! Логіки будинку тут немає — вона в ядрі (окремий процес, HTTP і WebSocket на 127.0.0.1).

mod desktop;
mod here;
mod memory;
mod mode;
mod owner;
mod pin;
mod renew;
mod rollback;
mod supervisor;
mod voice;
mod wake;
mod webview;

use std::sync::atomic::{AtomicBool, Ordering};

pub use supervisor::{clear_marker as clear_exit_marker, exited_on_purpose};
use std::sync::Mutex;

use serde::Serialize;
use tauri::{
    menu::{Menu, MenuItem, PredefinedMenuItem},
    tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent},
    AppHandle, Emitter, Manager, State, WindowEvent, Wry,
};

const DEFAULT_CORE_URL: &str = "http://127.0.0.1:8787";

#[derive(Serialize)]
struct CoreInfo {
    url: String,
    token: String,
    token_file: String,
    /// Що не так із ядром, якщо оболонка це знає (AH-261): "" | "port" | "hung" | "crash" | "launch".
    problem: String,
    /// Запис ядра про останнє падіння — лише коли воно не запускається.
    crash: String,
    /// Версія, до якої можна повернутись: ядро не запускається саме після оновлення (AH-280). Інакше порожньо.
    rollback: String,
}

/// Адреса ядра й токен API. Токен ядро кладе у файл профілю; сторінка сама його прочитати не може.
/// Питання до порту ядра блокує до кількох секунд, тож іде не в головному потоці.
#[tauri::command]
async fn core_info(app: AppHandle) -> Result<CoreInfo, String> {
    tauri::async_runtime::spawn_blocking(move || {
        core_info_now(&app.state::<supervisor::Supervisor>(), &app.package_info().version.to_string())
    })
        .await
        .map_err(|e| e.to_string())
}

fn core_info_now(sup: &supervisor::Supervisor, version: &str) -> CoreInfo {
    let url = std::env::var("CC_CORE_URL").unwrap_or_else(|_| DEFAULT_CORE_URL.into());
    let token_file =
        std::env::var("CC_CORE_TOKEN_FILE").unwrap_or_else(|_| sup.token_file().to_string_lossy().into_owned());
    // Ядра від оболонки немає, а порт відповідає не як ядро — там чужа програма: токен їй не віддаємо (AH-261).
    // «Порт зайнятий» перевіряємо свіжим питанням: щойно там відповідає Mozok, токен видається знову.
    let (held, has_child) = (sup.problem(), sup.has_child());
    let probe = (!has_child || held == "port").then(supervisor::Supervisor::probe);
    let (problem, give) = supervisor::shown(held, has_child, probe);
    let token = if give {
        std::fs::read_to_string(&token_file).map(|s| s.trim().to_string()).unwrap_or_default()
    } else {
        String::new()
    };
    let crash = if problem == "crash" { sup.crash_note() } else { String::new() };
    let rollback = if problem == "crash" || problem == "launch" {
        rollback::offer(&rollback::read(&sup.data_dir()), version, problem, sup.bundled()).unwrap_or_default()
    } else {
        String::new()
    };
    CoreInfo { url, token, token_file, problem: problem.into(), crash, rollback }
}

/// Підпис власника для одного запиту вікна до ядра (AH-253). Сам ключ сторінці не видається:
/// токен із файлу читає будь-яка програма користувача, а зміни ядро приймає лише з таким підписом.
/// `boot` — мітка запуску того, кому йде запит; `body` — тіло текстом або `body_sha` — його готовий відбиток.
#[tauri::command]
fn owner_sign(
    sup: State<supervisor::Supervisor>,
    boot: String,
    method: String,
    target: String,
    body: Option<String>,
    body_sha: Option<String>,
) -> String {
    sup.owner_sign(&boot, &method, &target, body.as_deref(), body_sha.as_deref())
}

/// Куди відкрити застосунок: `--page settings`, `--action plex.restart`.
#[derive(Clone, Default, Serialize)]
struct Intent {
    page: Option<String>,
    action: Option<String>,
    /// Запуск разом із системою: вікно не показувати, лише трей.
    hidden: bool,
}

fn parse_intent(args: &[String]) -> Intent {
    let value = |flag: &str| {
        args.iter()
            .position(|a| a == flag)
            .and_then(|i| args.get(i + 1))
            .filter(|v| v.len() <= 64 && v.chars().all(|c| c.is_ascii_alphanumeric() || "._-".contains(c)))
            .cloned()
    };
    Intent {
        page: value("--page"),
        action: value("--action"),
        hidden: args.iter().any(|a| a == "--hidden"),
    }
}

struct Launch(Mutex<Intent>);

/// Намір першого запуску; віддається один раз. Далі (наглядач перезавантажив сторінку) вікно лишається
/// таким, як було: сховане в треї не вискакує.
#[tauri::command]
fn launch_intent(launch: State<Launch>) -> Intent {
    let again = Intent { hidden: true, ..Default::default() };
    std::mem::replace(&mut *launch.0.lock().unwrap(), again)
}

/// Поведінка оболонки, яку задає сторінка налаштувань.
struct Shell {
    /// true — закриття ховає вікно в трей; false — згортає на панель задач.
    close_to_tray: AtomicBool,
    tray_mark: std::sync::Mutex<String>, // який знак зараз у треї: "" — звичайний
    /// Linux підказок біля значка не має: стан — перший рядок меню.
    #[cfg(target_os = "linux")]
    state: MenuItem<Wry>,
    /// Пункти меню трея: підписи міняються разом із мовою інтерфейсу.
    open: MenuItem<Wry>,
    mute: MenuItem<Wry>,
    unmute: MenuItem<Wry>,
    quit: MenuItem<Wry>,
    hold: MenuItem<Wry>,
    unhold: MenuItem<Wry>,
}

#[tauri::command]
fn set_shell(shell: State<Shell>, mode: State<mode::Mode>, close_to_tray: bool, start_hidden: Option<bool>, look: Option<String>) {
    shell.close_to_tray.store(close_to_tray, Ordering::Relaxed);
    mode.remember(start_hidden.unwrap_or(false), look.unwrap_or_default());
}

/// Клієнт без з'єднання: «Без сповіщень» і «Призупинити» виконує сервер, тож пункти меню неактивні.
fn set_connected(app: &AppHandle, on: bool) {
    if let Some(shell) = app.try_state::<Shell>() {
        for item in [&shell.mute, &shell.hold] {
            let _ = item.set_enabled(on);
        }
        if !on {
            for item in [&shell.unmute, &shell.unhold] {
                let _ = item.set_enabled(false);
            }
        }
    }
}

/// Роль комп'ютера й відомості для екрана з'єднання (AH-185).
#[tauri::command]
async fn shell_mode(app: AppHandle) -> mode::ModeInfo {
    let intent = app.state::<Launch>().0.lock().unwrap().clone();
    mode::info(&app, &intent)
}

#[tauri::command]
async fn find_servers() -> Vec<mode::Server> {
    tauri::async_runtime::spawn_blocking(mode::discover).await.unwrap_or_default()
}

#[tauri::command]
async fn probe_server(app: AppHandle, address: String, fresh: Option<bool>) -> Result<mode::Server, String> {
    tauri::async_runtime::spawn_blocking(move || app.state::<mode::Mode>().probe(&address, fresh.unwrap_or(false))).await.map_err(|e| e.to_string())?
}

#[tauri::command]
async fn set_role(app: AppHandle, role: mode::Role, url: String, name: String, key: Option<String>) -> Result<(), String> {
    tauri::async_runtime::spawn_blocking(move || mode::set_role(&app, role, url, name, key.unwrap_or_default())).await.map_err(|e| e.to_string())?
}

/// Клієнт: показати у вікні сторінку сервера.
#[tauri::command]
async fn open_server(app: AppHandle) -> Result<(), String> {
    mode::open(&app)
}

/// Клієнт: повернутись на власну сторінку, щоб вибрати інший сервер або роль.
#[tauri::command]
async fn open_setup(app: AppHandle) {
    mode::go_home(&app, true);
}

/// Стан для трея: підказка й чи має сенс пункт «Увімкнути сповіщення».
#[tauri::command]
fn set_tray(app: AppHandle, shell: State<Shell>, tooltip: String, muted: bool, mark: Option<String>) {
    if let Some(tray) = app.tray_by_id("main") {
        // Знак у кольорі стану (AH-275); картинки малює scripts/tray_icons.py. Те саме двічі не ставимо: Windows перемальовує трей.
        // Немає значення — сторінка ще не знає стану: значок лишається, який був.
        let mut shown = shell.tray_mark.lock().unwrap_or_else(|e| e.into_inner());
        if let Some(mark) = mark.filter(|m| *m != *shown) {
            let icon = match mark.as_str() {
                "warn" => Some(tauri::include_image!("icons/tray-warn.png")),
                "crit" => Some(tauri::include_image!("icons/tray-crit.png")),
                "off" => Some(tauri::include_image!("icons/tray-off.png")),
                _ => app.default_window_icon().cloned(),
            };
            if icon.is_some() && tray.set_icon(icon).is_ok() {
                *shown = mark;
            }
        }
        let tooltip = tooltip.chars().take(120).collect::<String>();
        #[cfg(target_os = "linux")]
        let _ = shell.state.set_text(tooltip.replace('\n', " · "));
        let _ = tray.set_tooltip(Some(tooltip));
    }
    let _ = shell.unmute.set_enabled(muted);
}

/// Системне сповіщення Windows (AH-209): запит агента чи завершений хід, коли вікно не перед очима.
/// Лише короткий текст; натискання на сповіщення відкриває Mozok як другий запуск (single-instance покаже вікно).
#[tauri::command]
fn notify(app: AppHandle, title: String, body: String) {
    use tauri_plugin_notification::NotificationExt;
    let cut = |s: String, n: usize| s.chars().take(n).collect::<String>();
    let _ = app.notification().builder().title(cut(title, 80)).body(cut(body, 240)).show();
}

/// Підписи меню трея мовою інтерфейсу (сторінка шле їх на старті й при зміні мови).
#[tauri::command]
fn set_tray_labels(shell: State<Shell>, open: String, mute: String, unmute: String, quit: String) {
    for (item, text) in [(&shell.open, open), (&shell.mute, mute), (&shell.unmute, unmute), (&shell.quit, quit)] {
        let text: String = text.chars().take(60).collect();
        if !text.trim().is_empty() {
            let _ = item.set_text(text);
        }
    }
}

/// Пауза всієї системи: у меню трея активний лише доречний пункт.
#[tauri::command]
fn set_hold(shell: State<Shell>, held: bool, hold: String, unhold: String) {
    let _ = shell.hold.set_enabled(!held);
    let _ = shell.unhold.set_enabled(held);
    if !hold.is_empty() { let _ = shell.hold.set_text(hold); }
    if !unhold.is_empty() { let _ = shell.unhold.set_text(unhold); }
}

/// Сторінка стукає, що жива; довга тиша — наглядач перезавантажує її.
#[tauri::command]
fn ui_alive(app: AppHandle, sup: State<supervisor::Supervisor>, mode: State<mode::Mode>) {
    if !mode.is_client() {
        sup.ui_beat();
    } else if mode.ui_beat() {
        set_connected(&app, true);
    }
}

/// Вихід з Mozok після підтвердження у вікні: ядро вже попросили завершитись, решту зв'язки закриє Windows.
#[tauri::command]
fn quit_all(app: AppHandle) {
    std::thread::spawn(move || {
        app.state::<supervisor::Supervisor>().shutdown(true);
        app.exit(0);
    });
}

fn show_main(app: &AppHandle) {
    if let Some(w) = app.get_webview_window("main") {
        let _ = w.unminimize();
        let _ = w.show();
        let _ = w.set_focus();
    }
}

/// Чужі змінні оточення не повинні відкривати вікну порт налагодження чи підміняти йому рушій або профіль:
/// через них сторонній процес викликав би команди оболонки від імені сторінки (AH-253). У збірці для
/// розробки лишаємо як є — там цими змінними користуються.
fn scrub_env() {
    if cfg!(debug_assertions) {
        return;
    }
    for name in [
        "WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS",
        "WEBVIEW2_BROWSER_EXECUTABLE_FOLDER",
        "WEBVIEW2_USER_DATA_FOLDER",
        "WEBKIT_INSPECTOR_SERVER",
        "WEBKIT_INSPECTOR_HTTP_SERVER",
        "WEBKIT_EXEC_PATH",
        "WEBKIT_INJECTED_BUNDLE_PATH",
        "TAURI_WEBVIEW_AUTOMATION",
    ] {
        // SAFETY: перший рядок run() — інших потоків у процесі ще немає, оточення ніхто не читає.
        unsafe { std::env::remove_var(name) };
    }
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    scrub_env();
    let args: Vec<String> = std::env::args().collect();
    tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(|app, args, _cwd| {
            let intent = parse_intent(&args);
            if !intent.hidden {
                show_main(app);
            }
            let _ = app.emit("intent", intent);
        }))
        .plugin(tauri_plugin_autostart::init(
            tauri_plugin_autostart::MacosLauncher::LaunchAgent,
            Some(vec!["--hidden"]),
        ))
        .plugin(tauri_plugin_updater::Builder::new().build())
        .plugin(tauri_plugin_process::init())
        .plugin(tauri_plugin_notification::init())
        .plugin(
            tauri_plugin_global_shortcut::Builder::new()
                .with_handler(|app, _keys, event| voice::hotkey(app, event.state))
                .build(),
        )
        .manage(here::Here::default())
        .manage(Launch(Mutex::new(parse_intent(&args))))
        .invoke_handler(tauri::generate_handler![
            core_info,
            rollback::update_begin,
            rollback::update_skipped,
            rollback::update_unskip,
            rollback::rollback,
            owner_sign,
            launch_intent,
            set_shell,
            set_tray,
            set_tray_labels,
            notify,
            set_hold,
            ui_alive,
            quit_all,
            shell_mode,
            find_servers,
            probe_server,
            set_role,
            open_server,
            open_setup,
            here::here_start,
            here::here_say,
            here::here_stop,
            voice::voice_info,
            voice::voice_set,
            voice::voice_listen,
            voice::voice_play,
            voice::voice_stop,
            voice::voice_cue
        ])
        .setup(|app| {
            desktop::private(&mode::home_dir());
            if let Ok(profile) = app.path().app_local_data_dir() {
                desktop::private(&profile); // профіль рушія: cookie й сховище сторінки
            }
            let open = MenuItem::with_id(app, "open", "Відкрити", true, None::<&str>)?;
            let quit = MenuItem::with_id(app, "quit", "Вийти", true, None::<&str>)?;
            let mute = MenuItem::with_id(app, "mute60", "Без сповіщень на годину", true, None::<&str>)?;
            let unmute = MenuItem::with_id(app, "unmute", "Увімкнути сповіщення", false, None::<&str>)?;
            let sep1 = PredefinedMenuItem::separator(app)?;
            let sep2 = PredefinedMenuItem::separator(app)?;
            let hold = MenuItem::with_id(app, "hold60", "Призупинити на годину", true, None::<&str>)?;
            let unhold = MenuItem::with_id(app, "unhold", "Зняти паузу", false, None::<&str>)?;
            let sep3 = PredefinedMenuItem::separator(app)?;
            let menu = Menu::with_items(app, &[&open, &sep1, &mute, &unmute, &sep2, &hold, &unhold, &sep3, &quit])?;
            #[cfg(target_os = "linux")]
            let state = MenuItem::with_id(app, "state", "Mozok", false, None::<&str>)?;
            #[cfg(target_os = "linux")]
            menu.prepend(&state)?;
            let mode = mode::Mode::load();
            let place = supervisor::CorePlace::find(mode.core_dir(), app.path().resource_dir().ok());
            app.manage(supervisor::Supervisor::new(place));
            app.manage(mode);
            webview::start(app.handle().clone());
            memory::start(app.handle().clone());
            // Голос (AH-196): мікрофон відкривається лише на час репліки.
            let kws = app.path().resource_dir().ok().map(|d| d.join("kws"));
            if !kws.as_deref().is_some_and(wake::available) {
                eprintln!("voice: моделі слова-активатора поруч немає");
            }
            app.manage(voice::Voice::start(app.handle().clone(), kws));
            voice::apply_hotkey(app.handle());
            app.manage(Shell {
                close_to_tray: AtomicBool::new(true),
                tray_mark: Default::default(),
                #[cfg(target_os = "linux")]
                state: state.clone(),
                open: open.clone(),
                mute: mute.clone(),
                unmute: unmute.clone(),
                quit: quit.clone(),
                hold: hold.clone(),
                unhold: unhold.clone(),
            });
            // Клієнт не запускає нічого свого: лише стежить за сторінкою сервера.
            // Ролі ще не вибирали — теж: ядро в інсталяторі є завжди, а сервером стає лише обраний комп'ютер.
            let mode = app.state::<mode::Mode>();
            if mode.is_client() {
                mode::watch(app.handle().clone());
            } else if mode.is_server() {
                supervisor::start(app.handle().clone());
            }
            TrayIconBuilder::with_id("main")
                .icon(app.default_window_icon().expect("icon").clone())
                .tooltip("Mozok")
                .menu(&menu)
                .show_menu_on_left_click(false)
                .on_menu_event(|app, event| match event.id.as_ref() {
                    "open" => show_main(app),
                    // Вихід зупиняє весь дім під наглядом, тож підтверджує сторінка — модальним вікном із наслідками.
                    // Клієнт закриває лише себе: дім лишається під наглядом сервера.
                    "quit" if app.state::<mode::Mode>().is_client() || !app.state::<mode::Mode>().is_server() || !app.state::<supervisor::Supervisor>().managed() => {
                        supervisor::write_marker();
                        app.exit(0);
                    }
                    "quit" => { show_main(app); let _ = app.emit("tray", "quit"); }
                    "hold60" => { let _ = app.emit("tray", "hold60"); }
                    "unhold" => { let _ = app.emit("tray", "unhold"); }
                    // Mute виконує сторінка: вона тримає з'єднання з ядром і живе, поки вікно сховане.
                    "mute60" => { let _ = app.emit("tray", "mute60"); }
                    "unmute" => { let _ = app.emit("tray", "unmute"); }
                    _ => {}
                })
                .on_tray_icon_event(|tray, event| {
                    if let TrayIconEvent::Click {
                        button: MouseButton::Left,
                        button_state: MouseButtonState::Up,
                        ..
                    } = event
                    {
                        show_main(tray.app_handle());
                    }
                })
                .build(app)?;
            // Запуск без вікна там, де немає трея: хай буде хоча б на панелі задач.
            if app.state::<Launch>().0.lock().unwrap().hidden && !desktop::tray() {
                if let Some(w) = app.get_webview_window("main") {
                    let _ = w.minimize();
                    let _ = w.show();
                }
            }
            Ok(())
        })
        // Закриття ховає вікно в трей або згортає на панель задач (налаштування); вихід — з меню трея.
        .on_window_event(|window, event| {
            if let WindowEvent::CloseRequested { api, .. } = event {
                api.prevent_close();
                let to_tray = window.state::<Shell>().close_to_tray.load(Ordering::Relaxed);
                if to_tray && !desktop::tray() {
                    // Сховане нізвідки було б дістати, а вийти — нічим. Дім веде служба, їй вікно не потрібне.
                    supervisor::write_marker();
                    window.app_handle().exit(0);
                    return;
                }
                let _ = if to_tray { window.hide() } else { window.minimize() };
            }
        })
        .run(tauri::generate_context!())
        .expect("error while running Mozok");
}
