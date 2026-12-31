fn main() {
    // Explicit list: the server page shown by a client gets only some of these (src/mode.rs, REMOTE).
    let commands = tauri_build::AppManifest::new().commands(&[
        "core_info",
        "owner_sign",
        "launch_intent",
        "set_shell",
        "set_tray",
        "set_tray_labels",
        "set_hold",
        "notify",
        "ui_alive",
        "quit_all",
        "shell_mode",
        "find_servers",
        "probe_server",
        "set_role",
        "open_server",
        "open_setup",
        "voice_info",
        "voice_set",
        "voice_listen",
        "voice_play",
        "voice_stop",
        "voice_cue",
        "update_begin",
        "update_skipped",
        "update_unskip",
        "rollback",
    ]);
    tauri_build::try_build(tauri_build::Attributes::new().app_manifest(commands)).expect("tauri build");
}
