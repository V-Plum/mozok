// Голос на цьому комп'ютері (AH-196). Оболонка слухає мікрофон і грає звук; сторінка носить запис серверу
// й відповідь назад — ключ пристрою є лише в неї. Сторінка живе й тоді, коли вікно сховане в трей.
import { ApiError, voiceAudio, voiceTurn, voiceWait } from "./core.svelte";
import { t } from "./i18n.svelte";
import { inShell, shell } from "./shell.svelte";
import type { VoiceTurn } from "./types";

export type VoicePhase = "idle" | "listening" | "thinking" | "speaking";
export const voice = $state({
  phase: "idle" as VoicePhase,
  heard: "", // що розпізнано в останньому зверненні
  queued: false, // агент ще зайнятий: звернення чекає своєї черги
  reply: "",
  error: "",
  at: 0, // коли змінилось востаннє: смужка у вікні гасне сама
});

type ShellEvent = { state: "listening" | "heard" | "speaking" | "idle"; reason?: string; audio?: string; ms?: number };
let turnNo = 0; // нове звернення скасовує очікування попереднього
let player: HTMLAudioElement | null = null;

const REASONS: Record<string, (name: string) => string> = {
  no_signal: (name) => t("Мікрофон «{name}» не передає звук. Оберіть інший: у налаштуваннях голосу або звуку Windows.", { name }),
  no_mic: () => t("Мікрофона не знайдено."),
  mic_failed: () => t("Мікрофон не відкрився: можливо, його зайняла інша програма."),
  silence: () => t("Нічого не чути: перевірте мікрофон."),
  no_speaker: () => t("Немає пристрою, щоб відтворити відповідь."),
  play_failed: () => t("Відповідь не вдалося відтворити."),
};

function set(phase: VoicePhase, more: Partial<typeof voice> = {}): void {
  Object.assign(voice, { queued: false }, more, { phase, at: Date.now() });
}

async function invoke<T>(cmd: string, args?: Record<string, unknown>): Promise<T> {
  return (await import("@tauri-apps/api/core")).invoke<T>(cmd, args);
}

function b64(buf: ArrayBuffer): string {
  const bytes = new Uint8Array(buf);
  let s = "";
  for (let i = 0; i < bytes.length; i += 0x8000) s += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(s);
}

/** Грає відповідь: у застосунку — оболонка (чутно й зі схованим вікном), у браузері — сама сторінка. */
export async function playAudio(data: ArrayBuffer, type: string): Promise<void> {
  if (inShell) return invoke("voice_play", { audio: b64(data) });
  stopAudio();
  const url = URL.createObjectURL(new Blob([data], { type }));
  player = new Audio(url);
  player.onended = player.onerror = () => { URL.revokeObjectURL(url); if (voice.phase === "speaking") set("idle"); };
  set("speaking");
  await player.play();
}
export function stopAudio(): void {
  if (inShell) void invoke("voice_stop").catch(() => {});
  player?.pause();
  player = null;
}

/** Веде звернення до кінця: чекає розпізнавання, відповіді агента й озвучення. */
export async function follow(first: VoiceTurn, mine = ++turnNo): Promise<VoiceTurn> {
  let turn = first;
  const until = Date.now() + 8 * 60_000 // разом із чергою;
  while (turn.state !== "done" && turn.state !== "failed") {
    if (mine !== turnNo) return turn;
    if (Date.now() > until) throw new ApiError(504, t("Відповіді немає надто довго."));
    const queued = turn.state === "queued";
    if (turn.heard !== voice.heard || queued !== voice.queued) set("thinking", { heard: turn.heard, queued });
    turn = await voiceWait(turn.id, turn.state);
  }
  if (mine !== turnNo) return turn;
  if (turn.state === "failed") throw new ApiError(500, turn.error || t("Не вдалося обробити звернення."));
  set(turn.audio ? "thinking" : "idle", { heard: turn.heard, reply: turn.reply, error: turn.error });
  if (turn.audio) {
    const a = await voiceAudio(turn.id);
    if (mine === turnNo) await playAudio(a.data, a.type);
  }
  return turn;
}

function fail(e: unknown): void {
  set("idle", { error: e instanceof ApiError && e.text ? e.text : t("Сервер не відповів на голосове звернення.") });
  if (inShell) void invoke("voice_cue", { kind: "error" }).catch(() => {});
}

async function heard(audio: string): Promise<void> {
  const mine = ++turnNo;
  set("thinking", { heard: "", reply: "", error: "" });
  try {
    const raw = Uint8Array.from(atob(audio), (c) => c.charCodeAt(0));
    const turn = await voiceTurn(new Blob([raw], { type: "audio/wav" }), shell.mode?.device || t("цей комп'ютер"));
    await follow(turn, mine);
  } catch (e) {
    if (mine === turnNo) fail(e);
  }
}

/** Слухати події оболонки. Викликають раз, коли сторінка піднялась у застосунку. */
export async function initVoice(): Promise<() => void> {
  if (!inShell) return () => {};
  const { listen } = await import("@tauri-apps/api/event");
  return listen<ShellEvent>("voice", ({ payload: e }) => {
    if (e.state === "listening") {
      turnNo++;
      set("listening", { heard: "", reply: "", error: "" });
    } else if (e.state === "heard" && e.audio) {
      void heard(e.audio);
    } else if (e.state === "speaking") {
      set("speaking");
    } else if (e.state === "idle") {
      const why = e.reason ? REASONS[e.reason]?.(e.audio ?? "") : "";
      if (why) set("idle", { error: why });
      else if (voice.phase === "listening" || voice.phase === "speaking") set("idle");
    }
  });
}

/** Кнопка «Сказати»: почати чи закінчити репліку без гарячої клавіші. */
export function listenNow(on: boolean): void {
  if (inShell) void invoke("voice_listen", { on }).catch(() => {});
}
export const voiceLocal = () => invoke<import("./types").VoiceLocal>("voice_info");
export const voiceLocalSet = (settings: import("./types").VoiceLocal["settings"]) => invoke<import("./types").VoiceLocal>("voice_set", { settings });
