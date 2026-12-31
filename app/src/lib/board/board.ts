// Дошка доручень (AH-234): типи й виклики ядра. name, body, said, answer — слова людей і агентів: без перекладу.
import { call } from "$lib/core.svelte";

export type TaskState = "proposed" | "open" | "taken" | "waiting" | "done" | "failed" | "cancelled";
export interface BoardTask {
  id: number; name: string; body: string; link: string; state: TaskState;
  by: string; agent: boolean; accepted: boolean; // agent — записав агент; accepted — власник погодився
  created: number; taken: number | null; seen: number | null; closed: number | null;
  ask: number | null; note: string | null; // ask — номер питання: відповідь діє лише на те, яке видно
  said: string | null; answer: string | null; out: string | null;
  who: { name: string; chat: string | null } | null;
  live: "" | "working" | "asks" | "idle" | "gone"; // що зараз із розмовою Mozok (у закритої задачі: idle — розмова ще є); порожньо — сесія ззовні
}
export interface BoardRun { id: string; name: string; running: boolean; chat: string | null; at?: number; ok?: boolean | null; note: string; next: number | null }
export interface BoardInfo { items: BoardTask[]; runs: BoardRun[]; max_name: number; max_body: number; max_said: number; opened?: string }

export const boardGet = () => call<BoardInfo>("/api/v1/board");
export const boardPost = (body: Record<string, unknown>) => call<BoardInfo>("/api/v1/board", body);
