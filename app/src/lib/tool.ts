import { t } from "./i18n.svelte";

/** Дозволи, які Codex просить окремо від команд і правок. */
const RIGHTS: Record<string, () => string> = {
  CodexNetwork: () => t("Codex: доступ до мережі"), CodexFolderWrite: () => t("Codex: запис у будь-яку теку"), CodexPermissions: () => t("Codex: ширші права"),
  CodexInput: () => t("Codex: ввід у запущену програму"), CodexRemove: () => t("Codex: вилучити чи перейменувати файл"),
};
export const toolName = (n: string | undefined) => RIGHTS[n ?? ""]?.() ?? (n ?? "").replace(/^mcp__([^_]+(?:_[^_]+)*?)__/, "$1 · ");
