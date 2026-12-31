// Бейдж розділу (AH-273): число подій, які варто побачити, і колір за найважчою з них. Рахує ядро; старіше ядро
// бейджів не віддає — тоді лишається лічильник «Вхідних», як був.
import { core } from "$lib/core.svelte";
import { t } from "$lib/i18n.svelte";

export type Badge = { n: number; level: "info" | "warn" | "crit"; title: string };
export function badge(id: string, needs: number, unread: number): Badge | null {
  if (!core.online) return null;
  const all = core.state?.badges;
  const b = all ? all[id] : id === "inbox" && needs + unread ? { n: needs + unread, level: needs ? ("warn" as const) : ("info" as const) } : null;
  if (!b || !b.n) return null;
  const title =
    id === "inbox" && needs ? t("чекає на вас: {n}", { n: needs })
    : id === "inbox" ? t("непрочитаного: {n}", { n: b.n })
    : id === "updates" ? t("чекає оновлень чи перезапуску: {n}", { n: b.n })
    : b.level === "crit" ? t("варто побачити: {n}, серед них є проблема", { n: b.n })
    : b.level === "warn" ? t("варто побачити: {n}", { n: b.n })
    : t("нового: {n}", { n: b.n });
  return { ...b, title };
}

const LEVELS = ["info", "warn", "crit"] as const;
/** Один бейдж на кілька розділів: сума подій і найважчий рівень. */
export function together(all: Badge[]): Badge | null {
  if (!all.length) return null;
  const n = all.reduce((sum, m) => sum + m.n, 0);
  return { n, level: LEVELS[Math.max(...all.map((m) => LEVELS.indexOf(m.level)))], title: t("варто побачити: {n}", { n }) };
}
