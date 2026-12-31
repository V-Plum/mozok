// Стан у логотипі (AH-275): ядро знака — власний стан ядра Mozok, три секції — скільки модулів мають проблему.
import type { Group, Health } from "./types";

export type MarkStatus = { core: Health; parts: [Health, Health, Health] };
const RANK: Record<string, number> = { crit: 2, warn: 1 };

/** Група «Ядро» (з рушіями) — центр знака; решта груп — модулі. Секції за модулями не закріплено: вони показують кількість —
 *  одна, кілька (дві) або всі, найважчі першими. Поки нічого не відомо — сірий, а не жовтий. */
export function markStatus(groups: Group[] | undefined, online: boolean, failed: boolean): MarkStatus {
  const grey: MarkStatus["parts"] = ["unknown", "unknown", "unknown"];
  if (!online) return { core: failed ? "crit" : "unknown", parts: grey };
  const core = groups?.find((g) => g.id === "core")?.state ?? "unknown";
  const rest = (groups ?? []).filter((g) => g.id !== "core");
  if (!rest.some((g) => g.state !== "unknown")) return { core, parts: grey };
  const bad = rest.map((g) => g.state).filter((s) => RANK[s]).sort((a, b) => RANK[b] - RANK[a]);
  const lit = !bad.length ? 0 : bad.length === 1 ? 1 : bad.length < rest.length ? 2 : 3;
  return { core, parts: [0, 1, 2].map((i) => (i < lit ? (bad[i] ?? bad[bad.length - 1]) : "ok")) as MarkStatus["parts"] };
}
