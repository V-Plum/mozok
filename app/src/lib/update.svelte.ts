// Оновлення застосунку: підписані релізи з GitHub (оновлювач Tauri перевіряє підпис перед встановленням).
import type { Update } from "@tauri-apps/plugin-updater";
import { prefs } from "./prefs.svelte";
import { loadMode } from "./shell.svelte";

/** command — застосунок сам не оновлюється: Linux, де службу й вікно оновлює `sudo mozok update` (AH-322). */
type Status = "idle" | "command" | "checking" | "none" | "available" | "skipped" | "installing" | "error";

export const upd = $state({
  version: "", // встановлена
  status: "idle" as Status,
  next: "", // доступна
  notes: "",
  progress: 0, // 0..1 під час завантаження
  checkedAt: 0,
  rolling: false, // саме повертаємо попередню версію (AH-280)
});

let found: Update | null = null;
const inShell = () => "__TAURI_INTERNALS__" in window;

export async function checkUpdate(): Promise<void> {
  if (!inShell() || upd.status === "command" || upd.status === "checking" || upd.status === "installing") return;
  upd.status = "checking";
  try {
    const { check } = await import("@tauri-apps/plugin-updater");
    found = await check();
    upd.checkedAt = Date.now();
    if (found) {
      upd.next = found.version;
      upd.notes = found.body ?? "";
      // Версію, після якої ядро на цьому комп'ютері не запускалось, не пропонуємо й не ставимо самі (AH-280).
      const { invoke } = await import("@tauri-apps/api/core");
      const skipped = await invoke<string>("update_skipped").catch(() => "");
      if (skipped && skipped === found.version) {
        upd.status = "skipped";
        return;
      }
      upd.status = "available";
      if (prefs.autoUpdate) await installUpdate();
    } else {
      upd.status = "none";
    }
  } catch {
    upd.status = "error";
  }
}

export async function installUpdate(): Promise<void> {
  if (!found || upd.status === "installing") return;
  upd.status = "installing";
  upd.progress = 0;
  try {
    let total = 0, got = 0;
    await found.download((e) => {
      if (e.event === "Started") total = e.data.contentLength ?? 0;
      else if (e.event === "Progress") { got += e.data.chunkLength; upd.progress = total ? got / total : 0; }
    });
    // Оболонка запам'ятовує, з якої версії на яку йдемо: якщо ядро нової не запуститься, є куди повернутись.
    // Запис — уже після завантаження, просто перед встановленням: невдале завантаження не затирає попередній запис.
    // Без запису оновлення все одно ставимо (не блокувати ж його через файл стану), але мовчки це не лишається.
    const { invoke } = await import("@tauri-apps/api/core");
    await invoke("update_begin", { to: found.version }).catch((e) => console.warn("update_begin", e));
    await found.install();
    const { relaunch } = await import("@tauri-apps/plugin-process");
    await relaunch();
  } catch {
    upd.status = "error";
  }
}

/** Спробувати пропущену версію ще раз: рішення користувача. */
export async function retrySkipped(): Promise<void> {
  if (upd.status !== "skipped" || !found) return;
  const { invoke } = await import("@tauri-apps/api/core");
  await invoke("update_unskip").catch(() => {});
  upd.status = "available";
}

/** Повернути попередню версію (ядро нової не запускається). Після встановлення застосунок перезапускається сам. */
export async function rollbackNow(): Promise<string> {
  if (upd.rolling) return "";
  upd.rolling = true;
  try {
    const { invoke } = await import("@tauri-apps/api/core");
    await invoke("rollback");
    return "";
  } catch (e) {
    return String(e);
  } finally {
    upd.rolling = false;
  }
}

/** Версія, перша перевірка й повтор раз на добу. Повертає функцію зупинки. */
export function initUpdates(): () => void {
  if (!inShell()) return () => {};
  import("@tauri-apps/api/app").then((a) => a.getVersion()).then((v) => (upd.version = v)).catch(() => {});
  void loadMode().then((m) => { if (m.here) upd.status = "command"; }).catch(() => {});
  const first = setTimeout(checkUpdate, 15_000);
  const daily = setInterval(checkUpdate, 24 * 3600 * 1000);
  return () => { clearTimeout(first); clearInterval(daily); };
}
