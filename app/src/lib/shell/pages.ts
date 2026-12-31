// Розділи Mozok: назви, коли розділ є куди показувати, і які з них головні на телефоні.
import { core, isWeb } from "$lib/core.svelte";
import { t } from "$lib/i18n.svelte";
import type { Features } from "$lib/types";

export const PAGES = [
  // Назви — функції: переклад береться під час показу, а не під час завантаження модуля.
  { id: "setup", title: () => t("Майстер") },
  { id: "overview", title: () => t("Огляд") },
  { id: "inbox", title: () => t("Вхідні") },
  { id: "agents", title: () => t("Агенти") },
  { id: "jobs", title: () => t("Завдання") },
  { id: "backups", title: () => t("Бекапи") },
  { id: "updates", title: () => t("Оновлення") },
  { id: "data", title: () => t("Дані") },
  { id: "network", title: () => t("Мережа") },
  { id: "journal", title: () => t("Журнал") },
  { id: "settings", title: () => t("Налаштування") },
] as const;
export type Section = (typeof PAGES)[number];
export type PageId = Section["id"];
// Розділ, якому в цьому домі нічого показати, у меню не з'являється (AH-159).
const NEEDS: Partial<Record<PageId, (f: Features) => boolean>> = {
  setup: (f) => !!f.setup, jobs: (f) => f.jobs, backups: (f) => f.backups, data: (f) => f.model || f.collector, network: (f) => !!f.network,
};
// Пристрій із мережі без повного рівня розмов і терміналів агентів не бачить зовсім (AH-257).
export const visiblePages = () => PAGES.filter((p) => (!core.features ? p.id !== "setup" : (NEEDS[p.id]?.(core.features) ?? true)) && (p.id !== "agents" || ((!isWeb || core.web.level === "full") && core.features?.agents !== false)));
// Телефон (AH-213): унизу — чотири головні розділи з підписами, решта — під «Ще».
export const MAIN: PageId[] = ["overview", "setup", "inbox", "agents", "updates", "backups", "jobs", "settings"];
