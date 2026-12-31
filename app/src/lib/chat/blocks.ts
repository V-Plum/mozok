// Стрічка розмови: з подій ядра — картки, які бачить людина.
import type { ChatEvent } from "$lib/types";

export type Block =
  | { kind: "text" | "error" | "note" | "thought" | "snapshot" | "compact" | "undo" | "branch"; ev: ChatEvent }
  | { kind: "user"; ev: ChatEvent; state?: "queued" | "lost" }
  | { kind: "tool"; ev: ChatEvent; result?: ChatEvent; ask?: ChatEvent; answer?: ChatEvent; auto?: ChatEvent; children: ChatEvent[] }
  | { kind: "result"; ev: ChatEvent };
export type ToolBlock = Extract<Block, { kind: "tool" }>;

/** Події → блоки стрічки. */
export function blocksOf(events: ChatEvent[]): Block[] {
  const out: Block[] = [], tools = new Map<string, Extract<Block, { kind: "tool" }>>(), asks = new Map<string, Extract<Block, { kind: "tool" }>>();
  const said = new Map<number, Extract<Block, { kind: "user" }>>();
  for (const e of events) {
    if (e.parent && tools.has(e.parent)) {                 // робота субагента — всередині картки його виклику
      if (e.kind === "tool" || e.kind === "text") tools.get(e.parent)!.children.push(e);
      continue;
    }
    if (e.kind === "tool") {
      const b = { kind: "tool" as const, ev: e, children: [] };
      tools.set(e.tool_id ?? "", b);
      if (e.name !== "TodoWrite") out.push(b);              // список справ показано окремою карткою над полем вводу
    } else if (e.kind === "auto") {
      const b = tools.get(e.tool_id ?? "");
      if (b) b.auto = e;
    } else if (e.kind === "tool_result") {
      const b = tools.get(e.tool_id ?? "");
      if (b) b.result = e;
    } else if (e.kind === "ask") {
      let b = tools.get(e.tool_id ?? "");
      if (!b) { b = { kind: "tool", ev: e, children: [] }; out.push(b); }
      b.ask = e;
      asks.set(e.req ?? "", b);
    } else if (e.kind === "answer") {
      const b = asks.get(e.req ?? "");
      if (b) b.answer = e;
    } else if (e.kind === "user") {
      const b = { kind: "user" as const, ev: e, state: e.queued ? ("queued" as const) : undefined };
      said.set(e.seq, b);
      out.push(b);
    } else if (e.kind === "taken" || e.kind === "dropped") {   // доля повідомлення, надісланого посеред ходу
      for (const seq of [e.of ?? []].flat()) {
        const b = said.get(seq);
        if (b) b.state = e.kind === "taken" ? undefined : "lost";
      }
    } else out.push({ kind: e.kind, ev: e } as Block);
  }
  return out;
}

export function toolLine(e: ChatEvent): string {
  const i = (e.input ?? {}) as Record<string, unknown>;
  const pick = i.command ?? i.file_path ?? i.pattern ?? i.path ?? i.url ?? i.query ?? i.description ?? i.prompt ?? i.skill ?? "";
  return String(pick).split("\n")[0].slice(0, 160);
}
export const tid = (b: ToolBlock) => b.ev.tool_id ?? String(b.ev.seq);
export const pretty = (v: unknown) => (typeof v === "string" ? v : JSON.stringify(v, null, 2));
export const isAgent = (b: ToolBlock) => b.ev.name === "Agent" || b.ev.name === "Task";
export const agentLine = (e: ChatEvent) => { const i = (e.input ?? {}) as Record<string, unknown>; return String(i.description ?? i.prompt ?? "").split("\n")[0].slice(0, 160); };
export const agentKind = (e: ChatEvent) => String(((e.input ?? {}) as Record<string, unknown>).subagent_type ?? "");
// Перші рядки виводу — одразу під карткою, як у терміналі; решта — за клацанням.
export function peek(text: string | undefined): string {
  const rows = (text ?? "").trim().split("\n");
  return rows.slice(0, 3).map((r) => r.slice(0, 220)).join("\n") + (rows.length > 3 ? "\n…" : "");
}

// Список справ агента: останній виклик TodoWrite у головній розмові.
export type Todo = { content: string; status: string; activeForm?: string };
export function todosOf(events: ChatEvent[]): Todo[] {
  for (let k = events.length - 1; k >= 0; k--) {
    const e = events[k];
    if (e.kind === "tool" && e.name === "TodoWrite" && !e.parent) {
      const list = ((e.input ?? {}) as { todos?: unknown }).todos;
      return Array.isArray(list) ? list.filter((x): x is Todo => !!x && typeof x === "object" && typeof (x as Todo).content === "string") : [];
    }
  }
  return [];
}

/** Недописані відповіді агентові, за номером запиту: вибране, свій варіант, зауваження до плану; sent — уже в дорозі: другий клік не шле її вдруге. */
export type Replies = { picks: Record<string, string[]>; own: Record<string, string>; remarks: Record<string, string>; sent: Record<string, boolean> };
