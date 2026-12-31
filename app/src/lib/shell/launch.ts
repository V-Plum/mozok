// Запуск вікна: з'єднання з ядром, оновлення, намір із командного рядка, події трея, голос.
import { connect, core } from "$lib/core.svelte";
import { applyPrefs, prefs } from "$lib/prefs.svelte";
import { pushListen } from "$lib/push.svelte";
import { loadAutostart } from "$lib/settings/autostart.svelte";
import { inShell } from "$lib/shell.svelte";
import { initUpdates } from "$lib/update.svelte";
import { initVoice } from "$lib/voice.svelte";
import { mute } from "./mute.svelte";
import { hold } from "./tray.svelte";

/** Для onMount головної сторінки; повертає прибирання. */
export function launch(go: (page: string | null | undefined, action?: string | null) => void, quit: () => void): () => void {
  const stop = connect();
  const stopUpdates = initUpdates();
  const stopPush = pushListen((p) => go(p));
  let unlisten = () => {};
  (async () => {
    if (!inShell) {
      go(new URLSearchParams(location.search).get("page")); // у браузері: ?page=data.store
      return;
    }
    const { invoke } = await import("@tauri-apps/api/core");
    const { listen } = await import("@tauri-apps/api/event");
    const { getCurrentWindow } = await import("@tauri-apps/api/window");
    type Intent = { page?: string | null; action?: string | null; hidden?: boolean };
    const intent = await invoke<Intent>("launch_intent");
    go(intent.page);
    unlisten = await listen<Intent>("intent", (e) => go(e.payload.page, e.payload.action));
    await applyPrefs();
    // «Запускати згорнутим» — лише для звичайного запуску; коли просять конкретну сторінку чи дію, вікно потрібне.
    const quiet = intent.hidden || (prefs.startHidden && !intent.page && !intent.action);
    if (!quiet) await getCurrentWindow().show();
    const unTray = await listen<string>("tray", (e) => {
      if (e.payload === "quit") quit();
      else if (e.payload === "hold60") hold(60);
      else if (e.payload === "unhold") hold(0);
      else mute(e.payload === "mute60" ? 60 : null);
    });
    // Наглядач в оболонці перезавантажує сторінку, якщо вона замовкла (вікно впало чи зависло).
    invoke("ui_alive").catch(() => {});
    const beat = setInterval(() => invoke("ui_alive").catch(() => {}), 20000);
    const unVoice = await initVoice();
    const unIntent = unlisten;
    unlisten = () => { unIntent(); unTray(); unVoice(); clearInterval(beat); };
    loadAutostart();
    // Дію з командного рядка відкриваємо, коли вже відомий перелік дій.
    if (intent.action) {
      const wait = setInterval(() => {
        if (core.actions[intent.action!]) { clearInterval(wait); go(null, intent.action); }
      }, 200);
      setTimeout(() => clearInterval(wait), 10000);
    }
  })();
  return () => { stop(); stopUpdates(); stopPush(); unlisten(); };
}
