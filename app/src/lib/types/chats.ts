// Розмови з агентом (AH-174), доручення, ролі, бюджет.
import type { AgentLimit } from "../types";
import type { AgentChoiceInfo, ErrandAgents } from "../settings/choice";

/** Розмова з агентом у власній оболонці (AH-174). */
export interface ChatMeta {
  id: string; title: string; cwd: string; model: string; effort: string; mode: string; role?: string; provider?: "claude" | "codex";
  created: number; last: number | null; alive: boolean; busy: boolean; waiting: number; unread?: boolean;
  allow?: string[]; allow_until?: Record<string, number>; budget?: ChatBudget; budget_blind?: boolean; unsure?: boolean; files_bytes?: number; // AH-176: правила «завжди дозволяти», обсяг вкладень
}
export interface ChatFound {
  chat: string; title: string; in_title: boolean; more: number;
  hits: { seq: number; t: number; who: "user" | "agent"; before: string; match: string; after: string }[];
}
export interface ChatEvent {
  seq: number; t: number;
  kind: "user" | "text" | "tool" | "tool_result" | "ask" | "answer" | "auto" | "result" | "error" | "note" | "thought" | "taken" | "dropped" | "snapshot" | "compact" | "undo" | "branch";
  manual?: boolean;
  restored?: string[]; deleted?: string[]; skipped?: { path: string; reason: string }[]; kept?: string | null; title?: string; // AH-225
  queued?: boolean; context?: string; stopped?: boolean; of?: number | number[]; tokens?: number;
  always?: boolean; exact?: boolean; full?: boolean; // AH-324: full — перелік дозволів повний; exact: команда — «завжди» лише на неї саму (true) або й того ні, бо задовга (false); немає — інструмент цілком
  once?: boolean; // AH-235: роль питає щоразу, «завжди» й «на годину» не пропонуємо
  question?: boolean; answers?: Record<string, string>; // AH-222: питання агента з варіантами
  plan?: boolean; plan_text?: string; plan_cut?: boolean; // AH-223: план агента на затвердження
  diff?: FileDiff;
  text?: string; by?: string; parent?: string; tool_id?: string; name?: string; input?: unknown;
  ok?: boolean; more?: number; req?: string; allow?: boolean; message?: string; stale?: boolean; temp?: boolean; until?: number; budget?: BudgetStop;
  ms?: number; turns?: number; out_tokens?: number; subtype?: string;
  files?: { name: string; bytes: number; image: boolean; path: string; file?: string; thumb?: boolean }[];
}
/** Зміни файла для показу (AH-224): рядки дифу з «+», «-», пробілом або «@@ -a +b @@» на початку. */
export interface FileDiff { path: string; lines: string[]; added: number; removed: number; more: number; new: boolean; cut?: boolean; replaces?: boolean; unsure?: boolean; everywhere?: number }
/** Питання агента (інструмент AskUserQuestion). */
export interface AgentQuestion { question: string; header?: string; multiSelect?: boolean; options: { label: string; description?: string }[] }
export function questionsOf(input: unknown): AgentQuestion[] {
  const qs = (input as { questions?: unknown } | null)?.questions;
  return Array.isArray(qs) ? qs.filter((q): q is AgentQuestion => !!q && typeof q.question === "string" && Array.isArray(q.options)) : [];
}
/** Роль агента (AH-235): що розмові можна взагалі, незалежно від дозволів. */
export interface AgentRole { id: string; title: string; note: string; hidden?: boolean; own?: boolean; ask?: boolean; cli?: string[]; snapshot?: boolean }
/** Доручення агентові за розкладом (AH-203). */
export interface Errand {
  role?: string; provider?: string;
  id: string; title: string; prompt: string; daily?: string | null; weekly?: string | null; cwd: string; model: string; effort: string;
  budget: ChatBudget; next?: number | null; paused: boolean; running: boolean; chat: string | null; by?: string | null; allow?: string[];
  telegram?: boolean; telegram_last?: { error: string }; // AH-243
  last?: { at: number; ok: boolean | null; note: string; chat?: string } | null;
}
export interface ErrandsInfo extends ErrandAgents {
  items: Errand[]; max: number; models: string[]; efforts: string[]; default_cwd: string;
  budget_max: Required<ChatBudget>; default_budget: ChatBudget; max_prompt: number; keep: number; opened?: string | null;
  allow_policy?: "errand" | "run"; roles?: AgentRole[];
  telegram?: { error: string; to: string }; // куди йде підсумок у Telegram; error — чому нікуди
}
/** Підказка згадки через @ (AH-226): id — те, що піде агентові; name і where — чужий текст, без перекладу. */
export interface MentionItem { kind: "entity" | "automation" | "file"; id: string; name: string; where: string }
/** Бюджет ходу (AH-239): хвилин на хід, викликів інструментів на хід, частка п'ятигодинного ліміту підписки у %. */
export interface ChatBudget { minutes?: number; steps?: number; limit?: number }
/** Яку межу бюджету перевищено. */
export interface BudgetStop { kind: "minutes" | "steps" | "limit"; n: number; used?: number }
/** Що зробить скасування правок файлів від повідомлення (AH-225). */
export interface UndoPlan {
  seq: number; t: number; shell: number; tools: string[]; agents: number; plan: string; kept_in: string;
  files: { path: string; do: "restore" | "delete" | "none"; reason?: string; gone?: boolean }[];
}
export interface ChatsInfo {
  budget_max?: Required<ChatBudget>; roles?: AgentRole[]; // AH-235
  chats: ChatMeta[]; models: string[]; efforts: string[]; modes: string[]; max: number;
  available: boolean; default_cwd: string; opened?: string; choice?: AgentChoiceInfo;
  limits?: { items: AgentLimit[]; updated: number | null } | null; max_chat_bytes?: number; // AH-176
  codex?: { available: boolean; ready: boolean; problem: string; efforts: string[]; limits: { items: AgentLimit[]; updated: number | null } | null; // AH-237
            models: { id: string; title: string; efforts: string[]; default: boolean }[] };
}
export interface ChatView {
  chat: ChatMeta; rev: number; partial: string; events: ChatEvent[]; pending: string[]; opinions?: Record<string, import("$lib/approvals/opinion").Opinion>; // AH-328: за номером запиту
  phase?: { what?: "waiting" | "thinking" | "writing" | "tool" | "stopping" | "compacting"; since?: number; name?: string; tokens?: number };
  turn_since?: number; now?: number;
  info: { model?: string; mode?: string; version?: string; commands?: string[]; context_tokens?: number; context_window?: number;
          mcp?: { name: string; status: string }[] };
}
