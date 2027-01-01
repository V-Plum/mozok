// Назви й формати сторінки «Дані», спільні для її вкладок: ролі, розміри, час, числа.
import { locale, t } from "$lib/i18n.svelte";

export const ROLES: Record<string, () => string> = {
  lights: () => t("Світло"), switches: () => t("Вимикачі"), presence_motion: () => t("Присутність і рух"), covers: () => t("Штори й ворота"),
  climate: () => t("Клімат"), energy: () => t("Енергія"), environment: () => t("Середовище"), battery: () => t("Батареї"), media: () => t("Медіа"),
  sensors_other: () => t("Інші датчики"), binary_sensors_other: () => t("Інші двійкові датчики"), device_settings: () => t("Налаштування пристроїв"),
  safety_sensors: () => t("Датчики безпеки"), person: () => t("Людина"), tracker: () => t("Трекер"),
  frigate_object: () => t("Об'єкти з камер"), openings: () => t("Двері й вікна"), cameras: () => t("Камери"), locks: () => t("Замки"), people: () => t("Люди"),
};
export const roleName = (r: string | null | undefined) => (r ? (ROLES[r]?.() ?? r) : t("без ролі"));
export const num = (n: unknown) => (typeof n === "number" ? n.toLocaleString(locale()) : "—");
export function size(b: number | null | undefined): string {
  if (b == null) return "—";
  if (b >= 1e9) return t("{n} ГБ", { n: (b / 1e9).toFixed(1) });
  if (b >= 1e6) return t("{n} МБ", { n: (b / 1e6).toFixed(1) });
  return t("{n} КБ", { n: Math.max(1, Math.round(b / 1e3)) });
}
export function stamp(ts: number): string {
  return new Date(ts * 1000).toLocaleString(locale(), { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
}
export function hh(ts: number): string {
  return new Date(ts * 1000).toLocaleTimeString(locale(), { hour: "2-digit", minute: "2-digit" });
}
