// Системні сповіщення про нове у «Вхідних».
import { core } from "$lib/core.svelte";
import { t } from "$lib/i18n.svelte";
import { prefs } from "$lib/prefs.svelte";
import { push } from "$lib/push.svelte";
import { inShell } from "$lib/shell.svelte";
import { toolName } from "$lib/tool";
import { questionsOf } from "$lib/types";

async function osNotify(title: string, body: string) {
  try {
    if (inShell) await (await import("@tauri-apps/api/core")).invoke("notify", { title, body });
    else if (typeof Notification !== "undefined" && Notification.permission === "granted") new Notification(title, { body });
  } catch {}
}

/** Викликати під час створення головної сторінки. */
export function watchInbox() {
  // Нове у скриньці, коли вікно не перед очима, — системне сповіщення. Те, що вже було на момент відкриття, не новина.
  let known: Set<string> | null = null;
  $effect(() => {
    const st = core.state, list = st?.inbox;
    if (!list) return;
    const ids = new Set(list.map((i) => i.id));
    const fresh = known === null ? [] : list.filter((i) => !known!.has(i.id) && i.kind !== "alert");
    known = ids;
    if (push.on || prefs.osNotify === "off" || (document.hasFocus() && document.visibilityState === "visible")) return;
    for (const i of fresh) {
      if (i.kind === "approval") {
        const a = st?.approvals?.find((x) => x.id === i.approval);
        osNotify(t("{name} просить дозволу", { name: (a?.actor ?? "").replace(/^mcp:/, "") }), a ? `${a.title}: ${a.target}` : "");
      } else if (i.kind === "unknown") osNotify(t("Невідомо, чим скінчилась дія"), (i.detail ?? "").slice(0, 200));
      else if (i.kind === "board") {
        if (i.ask || prefs.osNotify === "all") osNotify(i.ask ? t("Агент питає") : t("Агент пропонує задачу"), `${i.name}${i.body ? ": " + i.body.slice(0, 160) : ""}`);
      } else if (i.kind === "ask" && i.question) osNotify(t("Агент питає"), `${i.name}: ${questionsOf(i.input)[0]?.question ?? ""}`);
      else if (i.kind === "ask" && i.plan) osNotify(t("Агент подав план"), `${i.name}${i.body ? ": " + i.body.slice(0, 160) : ""}`);
      else if (i.kind === "ask") osNotify(t("Агент просить дозволу"), `${i.name}: ${toolName(i.tool)}`);
      else if (prefs.osNotify === "all")
        osNotify(i.kind === "failed" ? t("Хід агента завершився з помилкою") : t("Агент закінчив"), `${i.name}${i.body ? ": " + i.body.slice(0, 160) : ""}`);
    }
  });
}
