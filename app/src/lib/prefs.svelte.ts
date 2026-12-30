// Кастомізація вигляду (docs/DESIGN.md, розділ «Кастомізація»). Зберігається локально.
import { N } from "./i18n.mark";
import { inShell } from "./shell.svelte";

export type Theme = "system" | "light" | "dark";
export type Lang = "uk" | "en";
export type LangPref = "system" | Lang;
export type Anim = "system" | "on" | "off";

export const ACCENTS = [
  { hue: 245, name: N("Синій") },
  { hue: 178, name: N("Бірюза") },
  { hue: 295, name: N("Фіалковий") },
  { hue: 5, name: N("Малиновий") },
  { hue: 65, name: N("Бурштин") },
  { hue: 145, name: N("Зелений") },
];

const KEY = "cc.prefs";
const defaults = {
  theme: "system" as Theme,
  hue: 245, // синій, під знак Mozok
  glass: true,
  compact: false,
  anim: "system" as Anim, // вибір людини; «Увімкнено» важить більше за системне «менше руху»
  motion: true, // підсумок для сторінок, рахує resolveMotion()
  closeToTray: true,
  startHidden: false, // «Запускати згорнутим»: вікно не відкривається, лише значок у треї
  autoUpdate: false,
  lang: "system" as LangPref,
  chatSnapshot: true, // нова розмова: дати агентові знімок стану дому з першим повідомленням (AH-229)
  osNotify: "all" as "all" | "asks" | "off", // системні сповіщення: усе з вхідної скриньки, лише запити агентів, нічого
  groupOrder: [] as string[], // порядок карток груп на «Огляді»; нові групи стають у кінець
  groupHidden: [] as string[], // сховані картки; з проблемою картка однаково показується
};

function load(): typeof defaults {
  try {
    const saved = JSON.parse(localStorage.getItem(KEY) ?? "{}");
    if (!saved.anim && saved.motion === false) saved.anim = "off"; // до AH-188 був лише вимикач
    return { ...defaults, ...saved };
  } catch {
    return { ...defaults };
  }
}

export const prefs = $state(load());

/** Вигляд одним рядком: клієнт показує екран з'єднання в тих самих кольорах і тією ж мовою. */
const LOOK = ["theme", "hue", "glass", "compact", "anim", "lang"] as const;
export const packLook = (): string => JSON.stringify(Object.fromEntries(LOOK.map((k) => [k, prefs[k]])));
export function wearLook(look: string): void {
  try {
    const saved = JSON.parse(look);
    for (const k of LOOK) if (typeof saved[k] === typeof prefs[k]) Object.assign(prefs, { [k]: saved[k] });
  } catch {}
}

/** «Як у системі»: українська система — українська, будь-яка інша — англійська. */
export function resolveLang(pref: LangPref): Lang {
  if (pref === "uk" || pref === "en") return pref;
  const sys = typeof navigator === "undefined" ? "uk" : navigator.language || "";
  return sys.toLowerCase().startsWith("uk") ? "uk" : "en";
}

const calm = typeof matchMedia === "undefined" ? null : matchMedia("(prefers-reduced-motion: reduce)");
function resolveMotion(): void {
  prefs.motion = prefs.anim === "system" ? !calm?.matches : prefs.anim === "on";
  document.documentElement.dataset.motion = prefs.motion ? "on" : "off";
}
calm?.addEventListener("change", resolveMotion);

export async function applyPrefs() {
  const el = document.documentElement;
  if (prefs.theme === "system") delete el.dataset.theme;
  else el.dataset.theme = prefs.theme;
  el.dataset.glass = prefs.glass ? "on" : "off";
  el.dataset.density = prefs.compact ? "compact" : "normal";
  resolveMotion();
  el.style.setProperty("--hue", String(prefs.hue));
  el.lang = resolveLang(prefs.lang);
  try {
    localStorage.setItem(KEY, JSON.stringify(prefs));
    localStorage.setItem("cc.theme", prefs.theme);
  } catch {}
  if (inShell) {
    // Матеріал вікна (Mica) має збігатися з темою застосунку, а не лише системи.
    const { invoke } = await import("@tauri-apps/api/core");
    await invoke("set_shell", { closeToTray: prefs.closeToTray, startHidden: prefs.startHidden, look: packLook() }).catch(() => {});
    const { getCurrentWindow } = await import("@tauri-apps/api/window");
    await getCurrentWindow().setTheme(prefs.theme === "system" ? null : prefs.theme).catch(() => {});
  }
}
