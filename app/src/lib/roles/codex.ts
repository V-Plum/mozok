// Чим роль у Codex відрізняється від тієї самої ролі в Claude Code: підказки під вибором ролі в новій розмові й дорученні.
import { t } from "$lib/i18n.svelte";
import type { AgentRole } from "$lib/types";

export function codexHints(role: AgentRole | undefined): string[] {
  if (!role) return [];
  if (role.id === "watcher") return [t("Codex читає файли лише командами, а команд ця роль не має: наглядач у Codex бачить дім і журнали Mozok, але не файли на комп'ютері.")];
  if (role.id === "maker") return [t("Codex читає файли командами, тож майстер питатиме вас і про читання.")];
  if (!role.own) return [];
  const has = (c: string) => role.cli?.includes(c) ?? false;
  return [
    ...(has("files") && !has("shell") ? [t("Codex читає файли лише командами, а команд ця роль не має: файлів на комп'ютері він не побачить.")] : []),
    ...(has("shell") ? [t("Codex читає файли командами, тож роль питатиме вас і про читання.")] : []),
    ...((has("shell") || has("edit")) && !role.ask ? [t("У Codex роль питає про кожну команду й правку, на яку ви не дали сталого дозволу, навіть якщо в ній вибрано не питати; у режимі «план» — про кожну команду.")] : []),
    ...(has("web") && role.ask ? [t("Codex шукає в інтернеті без запиту, тож роль, яка питає про кожну зміну, пошуку в ньому не має.")] : []),
  ];
}
