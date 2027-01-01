// Кастомізація вигляду (docs/DESIGN.md, розділ «Кастомізація»). Зберігається локально.
import { N } from "./i18n.mark";
import { inShell, isClient, type ShellMode } from "./shell.svelte";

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

const first = typeof localStorage !== "undefined" && !localStorage.getItem(KEY);
export const prefs = $state(load());

/** Вигляд одним рядком: клієнт показує екран з'єднання в тих самих кольорах і тією ж мовою. */
const LOOK = ["theme", "hue", "glass", "compact", "anim", "lang"] as const;
/** Те, що сторінка сервера не має загубити, коли зміниться її адреса (http → https): решта вибору людини. */
const REST = ["closeToTray", "autoUpdate", "chatSnapshot", "osNotify", "groupOrder", "groupHidden"] as const;
let absent = new Set<string>(); // чого не було в пам'яті оболонки: типове за вибір людини не видаємо
export const packLook = (): string => {
  const pick = (keys: readonly (keyof typeof defaults)[]) => JSON.stringify(Object.fromEntries(keys.filter((k) => !absent.has(k)).map((k) => [k, prefs[k]])));
  const all = pick([...LOOK, ...REST]);
  return all.length < 1900 ? all : pick(LOOK); // оболонка довшого рядка не приймає
};
export function wearLook(look: string): void {
  try {
    const saved = JSON.parse(look);
    absent = new Set(REST.filter((k) => !(k in saved)));
    for (const k of [...LOOK, ...REST]) if (typeof saved[k] === typeof prefs[k]) Object.assign(prefs, { [k]: saved[k] });
  } catch {}
}

/** Сервер перейшов на https (AH-187): для вікна клієнта це нова адреса з порожнім сховищем. Вигляд, мову й «запускати
 *  згорнутим» пам'ятає сама оболонка — беремо їх звідти, перш ніж записати типові. */
let carried: Promise<void> | null = null;
async function carry(): Promise<void> {
  if (!isClient || !first) return;
  try {
    const { invoke } = await import("@tauri-apps/api/core");
    const mode = await invoke<ShellMode>("shell_mode");
    if (!mode.look) return;
    wearLook(mode.look);
    absent.clear();
    prefs.startHidden = !!mode.start_hidden;
  } catch {}
}

const DEMO_LANG: Lang | null = (() => {
  const q = typeof location === "undefined" ? null : new URLSearchParams(location.search);
  const asked = q?.get("core") ? q.get("lang") : null;
  return asked === "uk" || asked === "en" ? asked : null;
})();

/** «Як у системі»: українська система — українська, будь-яка інша — англійська. */
export function resolveLang(pref: LangPref): Lang {
  if (pref === "uk" || pref === "en") return pref;
  if (DEMO_LANG) return DEMO_LANG; // сторінка демо говорить тією самою мовою, що й назви у вигаданому домі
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
  await (carried ??= carry());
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
