// Друга думка про запит агента (AH-236): типи й виклики ядра.
import { call, core } from "$lib/core.svelte";
import type { Approval } from "$lib/types";

export type OpinionMode = "auto" | "ask" | "off";
export interface Opinion {
  state: "none" | "running" | "done" | "failed"; at: number; // none — ще не питали: є лише слова агента
  verdict?: "fine" | "doubts" | "against"; uk?: string; en?: string; model?: string; by?: string;
  why?: string; // слова агента, що просить: чужий текст, без перекладу
}
interface Reply { pending: Approval[]; opinion?: { mode: OpinionMode; available: boolean; by?: string } | null }

/** Стан налаштування; null — ядро старіше. */
export const opinionInfo = async () => (await call<Reply>("/api/v1/approvals")).opinion ?? null;
export async function opinionSet(mode: OpinionMode) {
  return (await call<Reply>("/api/v1/opinion", { mode })).opinion ?? null;
}
export async function opinionAsk(id: string) {
  const r = await call<Reply>("/api/v1/opinion", { ask: id });
  if (core.state) core.state.approvals = r.pending;
}
