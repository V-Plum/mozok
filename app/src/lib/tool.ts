import { t } from "./i18n.svelte";

/** Дозволи, які Codex просить окремо від команд і правок. */
const RIGHTS: Record<string, () => string> = {
  CodexNetwork: () => t("Codex: доступ до мережі"), CodexFolderWrite: () => t("Codex: запис у будь-яку теку"), CodexPermissions: () => t("Codex: ширші права"),
  CodexInput: () => t("Codex: ввід у запущену програму"), CodexRemove: () => t("Codex: вилучити чи перейменувати файл"),
};
/** Коротка назва сталого дозволу для підписів кнопок: команда в ньому буває довгою. */
export const ruleName = (r: string) => (r.length > 80 ? toolName(r).slice(0, 80) + "…" : toolName(r));
export const toolName = (n: string | undefined): string => (n?.startsWith("CodexNetwork: ") ? `${toolName("CodexNetwork")} — ${n.slice(14)}` : undefined) ?? RIGHTS[n ?? ""]?.() ?? (n ?? "").replace(/^mcp__([^_]+(?:_[^_]+)*?)__/, "$1 · ");
