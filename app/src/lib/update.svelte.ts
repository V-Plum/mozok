// Оновлення застосунку: підписані релізи з GitHub (оновлювач Tauri перевіряє підпис перед встановленням).
import type { Update } from "@tauri-apps/plugin-updater";
import { prefs } from "./prefs.svelte";

type Status = "idle" | "checking" | "none" | "available" | "installing" | "error";

export const upd = $state({
  version: "", // встановлена
  status: "idle" as Status,
  next: "", // доступна
  notes: "",
  progress: 0, // 0..1 під час завантаження
  checkedAt: 0,
});

let found: Update | null = null;
const inShell = () => "__TAURI_INTERNALS__" in window;

export async function checkUpdate(): Promise<void> {
  if (!inShell() || upd.status === "checking" || upd.status === "installing") return;
  upd.status = "checking";
  try {
    const { check } = await import("@tauri-apps/plugin-updater");
    found = await check();
    upd.checkedAt = Date.now();
    if (found) {
      upd.next = found.version;
      upd.notes = found.body ?? "";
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
    await found.downloadAndInstall((e) => {
      if (e.event === "Started") total = e.data.contentLength ?? 0;
      else if (e.event === "Progress") { got += e.data.chunkLength; upd.progress = total ? got / total : 0; }
    });
    const { relaunch } = await import("@tauri-apps/plugin-process");
    await relaunch();
  } catch {
    upd.status = "error";
  }
}

/** Версія, перша перевірка й повтор раз на добу. Повертає функцію зупинки. */
export function initUpdates(): () => void {
  if (!inShell()) return () => {};
  import("@tauri-apps/api/app").then((a) => a.getVersion()).then((v) => (upd.version = v)).catch(() => {});
  const first = setTimeout(checkUpdate, 15_000);
  const daily = setInterval(checkUpdate, 24 * 3600 * 1000);
  return () => { clearTimeout(first); clearInterval(daily); };
}
