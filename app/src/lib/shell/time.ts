// Час словами для вікна: години, мітки записів, тривалість роботи.
import { locale, t } from "$lib/i18n.svelte";

export function clock(ts: number): string {
  return new Date(ts * 1000).toLocaleTimeString(locale(), { hour: "2-digit", minute: "2-digit" });
}

export function stamp(ts: number): string {
  const d = new Date(ts * 1000);
  const today = d.toDateString() === new Date().toDateString();
  return (today ? "" : d.toLocaleDateString(locale(), { day: "numeric", month: "short" }) + ", ") + clock(ts);
}

export function uptime(sec: number): string {
  const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60);
  return h >= 24 ? t("{d} д {h} год", { d: Math.floor(h / 24), h: h % 24 })
    : h ? t("{h} год {m} хв", { h, m }) : t("{m} хв", { m });
}

export function untilMorning(): number {
  const now = new Date(), at = new Date(now);
  at.setHours(8, 0, 0, 0);
  if (at <= now) at.setDate(at.getDate() + 1);
  return Math.ceil((at.getTime() - now.getTime()) / 60000);
}
