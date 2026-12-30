// Мови інтерфейсу. Ключ — український рядок-джерело (як у gettext); переклади — i18n.en.ts.
// Рядки, що приходять від ядра (назви груп, перевірок, дій, результати), тут не перекладаються:
// ядро саме відповідає мовою із заголовка Accept-Language.
import { EN } from "./i18n.en";
import { prefs, resolveLang, type Lang } from "./prefs.svelte";

export { EN };
export { N } from "./i18n.mark";

/** Мова, якою зараз говорить інтерфейс. Читає prefs.lang, тож реактивна. */
export function lang(): Lang {
  return resolveLang(prefs.lang);
}

/** Локаль для дат і часу. */
export function locale(): string {
  return lang() === "uk" ? "uk-UA" : "en-GB";
}

/** Переклад рядка; {name} замінюється значенням із vars. Без перекладу повертає джерело. */
export function t(s: string, vars?: Record<string, string | number>): string {
  let out = lang() === "en" ? (EN[s] ?? s) : s;
  if (vars) out = out.replace(/\{(\w+)\}/g, (m, k) => (k in vars ? String(vars[k]) : m));
  return out;
}
