// Назви й числа розмови словами: режими, зусилля, ліміти, час, розміри.
import { locale, t } from "$lib/i18n.svelte";
import type { AgentLimit } from "$lib/types";

export const sizeOf = (b: number) => (b >= 2 ** 20 ? t("{n} МБ", { n: (b / 2 ** 20).toFixed(1) }) : t("{n} КБ", { n: Math.max(1, Math.round(b / 1024)) }));
export const cli = (provider?: string) => (provider === "codex" ? "Codex" : "Claude Code");
export const MODEL: Record<string, string> = { fable: "Fable", opus: "Opus", sonnet: "Sonnet", haiku: "Haiku" };
export const modeName = (m: string, provider?: string) => (provider === "codex" && m === "acceptEdits" ? t("Правки й команди в теці без запиту") : ({
  manual: t("Питати дозволу"), default: t("Питати дозволу"), acceptEdits: t("Правки без запиту"), plan: t("План"), auto: t("Авто"),
} as Record<string, string>)[m] ?? m);
export const effortName = (e: string) => (({ low: t("Низьке"), medium: t("Середнє"), high: t("Високе"), xhigh: t("Дуже високе"), max: t("Максимальне") } as Record<string, string>)[e] ?? e);
export const limitName = (id: string) => (id === "five_hour" ? t("5 годин") : id === "seven_day" ? t("Тиждень") : id.startsWith("seven_day_") ? t("Тиждень") + " · " + id.slice(10) : id);
export function limitTip(l: AgentLimit): string {
  if (!l.resets_at) return limitName(l.id);
  if (l.expired) return t("Вікно вже оновилось. Нове значення прийде з першим ходом сесії.");
  return t("Оновиться о {at}", { at: new Date(l.resets_at * 1000).toLocaleString(locale(), { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) });
}
export const hhmm = (ts: number) => new Date(ts * 1000).toLocaleTimeString(locale(), { hour: "2-digit", minute: "2-digit" });
export const num = (n: number) => n.toLocaleString(locale());
export function took(ms: number | undefined): string {
  if (ms == null) return "";
  return ms < 60000 ? t("{n} с", { n: (ms / 1000).toFixed(ms < 10000 ? 1 : 0) }) : t("{m} хв {s} с", { m: Math.floor(ms / 60000), s: Math.round((ms % 60000) / 1000) });
}
export const span = (n: number) => (n < 60 ? t("{n} с", { n }) : t("{m} хв {s} с", { m: Math.floor(n / 60), s: n % 60 }));
export const samePath = (a: string, b: string) => a.trim().replace(/[\\/]+$/, "").replace(/\//g, "\\").toLowerCase() === b.trim().replace(/[\\/]+$/, "").replace(/\//g, "\\").toLowerCase();
export const mentionKind = (k: string) => (({ automation: t("автоматизація"), entity: t("сутність"), file: t("файл") } as Record<string, string>)[k] ?? k);

/** Поля нової розмови. */
export type ChatForm = { title: string; cwd: string; model: string; effort: string; mode: string; role: string; snapshot: boolean; provider: string };
/** Вкладення до наступного повідомлення. */
export type Att = { name: string; type: string; data: string; bytes: number; url: string };
