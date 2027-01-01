// Що роль дозволяє — словами: для переліку ролей і для профілю з іншого комп'ютера.
import { t } from "$lib/i18n.svelte";
import type { OwnRole, RoleWords } from "./types";

export function allows(r: OwnRole, w: RoleWords): string {
  const areas = w.areas.filter((a) => r.areas[a.id]).map((a) => a.title + " (" + (r.areas[a.id] === "act" ? t("зі змінами") : t("лише читання")) + ")");
  return [...areas, ...w.cli.filter((c) => r.cli.includes(c.id)).map((c) => c.title)].join(" · ");
}
