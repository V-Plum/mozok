// Трей і оболонка: підписи меню, значок стану, пауза всієї системи.
import { untrack } from "svelte";
import { activity, core, setHold, why } from "$lib/core.svelte";
import { t } from "$lib/i18n.svelte";
import { inShell, isClient } from "$lib/shell.svelte";
import type { Health } from "$lib/types";
import { toast } from "./toast.svelte";

// Пауза всієї системи з трея (AH-177): завдання не стартують, сповіщення мовчать; сама закінчується.
let holdUntil = $state<number | null>(null);
export async function hold(minutes: number) {
  try {
    holdUntil = (await setHold(minutes)).hold_until;
    toast(true, minutes ? t("Mozok на паузі на годину: завдання не стартують, сповіщення мовчать.") : t("Паузу знято."));
  } catch (e) {
    toast(false, why(e, t("Не вдалося змінити паузу: ядро не відповіло.")));
  }
}

/** Викликати під час створення головної сторінки. Значення — функції, щоб ефекти бачили їхні зміни. */
export function watchTray(now: { overall: () => Health; headline: () => string; needs: () => number }) {
  const held = $derived(holdUntil !== null && holdUntil * 1000 > Date.now());
  $effect(() => {
    if (!core.online) return;
    const look = () => activity().then((a) => (holdUntil = a.hold_until)).catch(() => {});
    look();
    const timer = setInterval(look, 30000);
    return () => clearInterval(timer);
  });
  $effect(() => {
    const args = { held, hold: t("Призупинити на годину"), unhold: t("Зняти паузу") };
    if (inShell)
      import("@tauri-apps/api/core").then(({ invoke }) => invoke("set_hold", args)).catch(() => {});
  });
  $effect(() => {
    const labels = {
      open: t("Відкрити"),
      mute: t("Без сповіщень на годину"),
      unmute: t("Увімкнути сповіщення"),
      quit: t("Вийти"),
    };

    if (inShell)
      import("@tauri-apps/api/core").then(({ invoke }) => invoke("set_tray_labels", labels)).catch(() => {});
  });

  // Знак у треї (AH-275): жовтий чи червоний за найгіршим станом, сірий — ядро мовчить. Міняється не частіше ніж раз на 4 с,
  // тож коротке мигання стану його не смикає; «невідомо» після старту — звичайний знак.
  const overall = $derived(now.overall());
  const trayWant = $derived(!core.online ? (core.seen || core.problem ? "off" : null) : overall === "warn" || overall === "crit" ? overall : "");
  let trayMark = $state<string | null>(null);      // null — ще не знаємо: оболонка лишає той значок, що є (сторінку могли перезавантажити посеред проблеми)
  let trayAt = 0;
  $effect(() => {
    const want = trayWant;
    if (want === null || want === untrack(() => trayMark)) return;
    const timer = setTimeout(() => { trayMark = want; trayAt = Date.now(); }, Math.max(1000, trayAt + 4000 - Date.now()));
    return () => clearTimeout(timer);
  });
  // Трей показує те саме, що й верх вікна: стан і Mute.
  $effect(() => {
    const st = core.state, needs = now.needs();
    const tooltip = `Mozok${isClient && core.web.host ? ` (${core.web.host})` : ""}: ${now.headline()}${needs ? " · " + t("чекає на вас: {n}", { n: needs }) : ""}${st?.mute.active ? " · " + t("без сповіщень") : ""}`;
    const muted = !!st?.mute.active, mark = trayMark;
    if (inShell)
      import("@tauri-apps/api/core").then(({ invoke }) => invoke("set_tray", { tooltip, muted, mark })).catch(() => {});
  });
}
