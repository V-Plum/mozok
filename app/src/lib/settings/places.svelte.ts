// Вкладки налаштувань (AH-357): які картки на якій вкладці, остання відкрита й шлях до картки з інших сторінок.
import { isWeb, remote } from "$lib/core.svelte";
import { t } from "$lib/i18n.svelte";
import { inShell, isClient } from "$lib/shell.svelte";

export const TABS = ["general", "home", "safety", "agents", "alerts", "net"] as const;
export type Tab = (typeof TABS)[number];
export const TAB_TITLE: Record<Tab, () => string> = {
  general: () => t("Загальне"), home: () => t("Дім"), safety: () => t("Безпека"),
  agents: () => t("Агенти"), alerts: () => t("Сповіщення"), net: () => t("Мережа й пристрої"),
};

const here = () => !remote();                 // лише вікно на цьому комп'ютері або пристрій власника
const app = () => !isWeb || isClient;
/** Картки за порядком на вкладці. when — чи має ця картка сенс тут; решту картка вирішує сама (ядро мовчить, не той рівень). */
export const CARDS = {
  look: { tab: "general", title: () => t("Вигляд") },
  guide: { tab: "general", title: () => t("Майстер налаштування"), when: here },
  voice: { tab: "general", title: () => t("Голос") },
  startup: { tab: "general", title: () => t("Запуск і вікно"), when: app },
  profile: { tab: "general", title: () => t("Перенести на інший комп'ютер"), when: here },
  about: { tab: "general", title: () => t("Про застосунок"), when: app },
  advanced: { tab: "general", title: () => "Advanced", when: () => !isWeb },
  ha: { tab: "home", title: () => "Home Assistant" },
  plugins: { tab: "home", title: () => t("Плагіни") },
  adapt: { tab: "home", title: () => t("Адаптація"), when: here },
  protect: { tab: "safety", title: () => t("Що небезпечно вмикати") },
  rules: { tab: "safety", title: () => t("Дозволи агентам") },
  errands: { tab: "safety", title: () => t("Дозволи доручень") },
  telegram: { tab: "safety", title: () => t("Схвалення в Telegram"), when: here },
  choice: { tab: "agents", title: () => t("Хто відповідає") },
  opinion: { tab: "agents", title: () => t("Друга думка") },
  skills: { tab: "agents", title: () => t("Скіли для агентів") },
  links: { tab: "agents", title: () => t("Агенти з інших комп'ютерів"), when: here },
  push: { tab: "alerts", title: () => t("Сповіщення на цей пристрій"), when: () => isWeb && !inShell },
  notices: { tab: "alerts", title: () => t("Сповіщення") },
  access: { tab: "net", title: () => t("Доступ із мережі"), when: here },
  device: { tab: "net", title: () => t("Цей пристрій"), when: () => isWeb },
  router: { tab: "net", title: () => t("Роутер") },
} satisfies Record<string, { tab: Tab; title: () => string; when?: () => boolean }>;
export type Card = keyof typeof CARDS;

const has = <T extends string>(all: Record<string, unknown> | readonly string[], x: string | null | undefined): x is T =>
  !!x && (Array.isArray(all) ? all.includes(x) : Object.hasOwn(all, x));
export const cardsOf = (tab: Tab) => (Object.keys(CARDS) as Card[]).filter((c) => CARDS[c].tab === tab && ((CARDS[c] as { when?: () => boolean }).when?.() ?? true));

const KEY = "cc.settings";
const saved = localStorage.getItem(KEY);
/** tab — яку вкладку обрала людина; empty — вкладки, де зараз нема жодної картки; card — до якої картки прокрутити. */
export const place = $state<{ tab: Tab; empty: Tab[]; card: Card | null }>({ tab: has<Tab>(TABS, saved) ? saved : "general", empty: [], card: null });

/** Вкладка, яку видно: порожня (ядро мовчить, пристрій без прав) не показується, але вибір людини лишається. */
export const shown = () => (place.empty.includes(place.tab) ? "general" : place.tab);
export function openTab(tab: Tab) {
  place.tab = tab;
  place.card = null;
  localStorage.setItem(KEY, tab);
}
/** «safety» або «protect» з адреси, палітри чи іншої сторінки. Невідоме чи порожнє — остання відкрита вкладка. */
export function openSetting(id: string | null | undefined) {
  if (has<Tab>(TABS, id)) return openTab(id);
  place.card = null;
  if (!has<Card>(CARDS, id)) return;
  openTab(CARDS[id].tab);
  place.card = id;
}
/** Місця для палітри команд: вкладки, а за ними картки. */
export const settingPlaces = () => {
  const root = t("Налаштування");
  return TABS.filter((tab) => cardsOf(tab).length).flatMap((tab) => [
    { id: "settings." + tab, page: "settings", title: TAB_TITLE[tab](), under: root, typed: true },
    ...cardsOf(tab).map((c) => ({ id: "settings." + c, page: "settings", title: CARDS[c].title(), under: root + " · " + TAB_TITLE[tab](), typed: true })),
  ]);
};
