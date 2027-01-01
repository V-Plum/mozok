//! Чого не вміє стільниця людини (AH-322). У Windows є все; у Linux трей і гарячі клавіші залежать від оболонки й сеансу.

use std::path::Path;

/// Чи є де показати значок. У чистому GNOME (Debian) трея немає: сховане вікно людина вже не знайшла б.
#[cfg(target_os = "linux")]
pub fn tray() -> bool {
    use gio::prelude::*;
    let ask = || -> Result<bool, gio::glib::Error> {
        let bus = gio::bus_get_sync(gio::BusType::Session, gio::Cancellable::NONE)?;
        let name = ("org.kde.StatusNotifierWatcher",).to_variant();
        let got = bus.call_sync(
            Some("org.freedesktop.DBus"), "/org/freedesktop/DBus", "org.freedesktop.DBus", "NameHasOwner",
            Some(&name), None, gio::DBusCallFlags::NONE, 2000, gio::Cancellable::NONE,
        )?;
        Ok(got.get::<(bool,)>().is_some_and(|x| x.0))
    };
    ask().unwrap_or(false)
}

#[cfg(not(target_os = "linux"))]
pub fn tray() -> bool {
    true
}

/// Чому програма не почує клавіш, натиснутих в інших вікнах; порожньо — почує. Додаток global-shortcut про Wayland мовчить:
/// він чіпляється до XWayland і каже «готово», хоча туди потрапляють лише клавіші програм X11.
fn deaf() -> &'static str {
    let var = |k: &str| std::env::var(k).unwrap_or_default();
    if cfg!(target_os = "linux") { deaf_in(&var("XDG_SESSION_TYPE"), &var("WAYLAND_DISPLAY"), &var("DISPLAY")) } else { "" }
}

/// Зайняти гарячу клавішу; помилка — чому не вийде.
pub fn hear(app: &tauri::AppHandle, keys: &str) -> Result<(), String> {
    use tauri_plugin_global_shortcut::GlobalShortcutExt;
    match deaf() {
        "" => app.global_shortcut().register(keys).map_err(|e| e.to_string()),
        why => Err(why.into()),
    }
}

fn deaf_in(kind: &str, wayland: &str, x11: &str) -> &'static str {
    if kind == "wayland" || !wayland.is_empty() || x11.is_empty() { "wayland" } else { "" }
}

/// Тека з ключем пристрою — лише для її людини, хоч якою її створено.
#[cfg(unix)]
pub fn private(dir: &Path) {
    use std::os::unix::fs::PermissionsExt;
    let made = std::fs::create_dir_all(dir).and_then(|_| std::fs::set_permissions(dir, std::fs::Permissions::from_mode(0o700)));
    if let Err(e) = made {
        eprintln!("desktop: {}: {e}", dir.display());
    }
}

#[cfg(not(unix))]
pub fn private(_dir: &Path) {}

#[cfg(test)]
mod tests {
    use super::deaf_in;

    #[test]
    fn keys_reach_us_only_on_x11() {
        assert_eq!(deaf_in("x11", "", ":0"), "");
        assert_eq!(deaf_in("", "", ":77"), "");
        assert_eq!(deaf_in("wayland", "wayland-0", ":0"), "wayland");
        assert_eq!(deaf_in("", "wayland-0", ":0"), "wayland");
        assert_eq!(deaf_in("tty", "", ""), "wayland");
    }
}
