// Бюджет ходу (AH-239): слова для межі, яку перевищено, і для самого бюджету.
import { t } from "$lib/i18n.svelte";
import type { BudgetStop, ChatBudget } from "$lib/types";

export function budgetWhy(b: BudgetStop): string {
  if (b.kind === "minutes") return t("хід тривав довше {n} хв", { n: b.n });
  if (b.kind === "steps") return t("агент зробив більше {n} кроків за хід", { n: b.n });
  return t("ліміт підписки використано на {used} % (межа {n} %)", { used: b.used ?? b.n, n: b.n });
}

export function budgetText(b: ChatBudget | undefined): string {
  const parts = [
    b?.minutes ? t("{n} хв на хід", { n: b.minutes }) : "",
    b?.steps ? t("{n} кроків на хід", { n: b.steps }) : "",
    b?.limit ? t("до {n} % ліміту", { n: b.limit }) : "",
  ].filter(Boolean);
  return parts.join(" · ");
}
