// Без вікна консолі в release-збірці на Windows.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

fn main() {
    // Сторож Windows (--watchdog) не піднімає Mozok після свідомого виходу; будь-який інший запуск знімає позначку.
    let watchdog = std::env::args().any(|a| a == "--watchdog");
    if watchdog && mozok_lib::exited_on_purpose() {
        return;
    }
    mozok_lib::clear_exit_marker();
    mozok_lib::run()
}
