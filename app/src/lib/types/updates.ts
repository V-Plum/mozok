// Оновлення, контрольовані перезапуски (AH-158) і копії (AH-171, AH-179).
import type { Health, Risk } from "../types";

/** Оновлення в Home Assistant (AH-158): сутність update.*. */
/** Висновок агента про оновлення (AH-249): думка, а не рішення — оновлення вона не запускає. */
export interface UpdateReview {
  risk: "low" | "medium" | "high";
  needed: "yes" | "optional" | "no";
  advice: "now" | "backup_first" | "wait" | "skip";
  why: string;
  benefit: string;
  where: string;
  version: string;
  at: number;
  by: string;
}
export interface UpdateItem {
  id: string;
  name: string;
  kind: "system" | "software" | "firmware";
  available: boolean;
  unavailable: boolean;
  installed: string | null;
  latest: string | null;
  skipped: string | null;
  auto: boolean;
  in_progress: boolean;
  percent: number | null;
  url: string;
  summary: string;
  has_notes: boolean;
  /** Стороння інтеграція: після встановлення код підхопиться лише з перезапуском Home Assistant (AH-267). */
  restart_after?: boolean;
  backup: boolean;
  /** Висновок агента для нинішньої версії, якщо її вже розбирали. */
  review?: UpdateReview;
  /** Розмова, де це оновлення розбирається, якщо вона ще відкрита. */
  review_chat?: string;
}
export interface UpdatesInfo {
  items: UpdateItem[];
  available: number;
  at: number | null;
  error: string;
  /** Для чого Home Assistant чекає перезапуску (його «проблеми» після оновлень). */
  restart?: { needed: boolean; for: { name: string; since: string | null }[] };
}
/** Ціль бекапу (AH-158): стан із журналу скрипта, розклад — із завдання. */
export interface BackupTarget {
  id: string;
  title: string;
  job: string;
  where: string;
  keeps: string;
  restorable: boolean;
  state: Health;
  last_ok: number | null;
  age_h: number | null;
  detail: string;
  lines: string[];
  schedule: string;
  paused: boolean;
  running: boolean;
  next: number | null;
  can_run: boolean;
  /** AH-171: сховище можна перевірити (`restic check`); на цілі є перелік архівів. */
  checkable?: boolean;
  has_archives?: boolean;
  type?: BackupRecord["type"] | null;
  check?: BackupCheck | null;
  /** AH-262: перевірка відновлення — останній підсумок, скільки днів тому, чи час хвилюватись. */
  verify?: { last: BackupVerify | null; days: number; stale: boolean; bad: boolean } | null;
}
export interface BackupVerify {
  at: number;
  ok: boolean | null;
  result: string;
  checked: number;
  matched: number;
  copy: string | null;
}
/** Налаштування копії (AH-179). */
export type BackupDest = { kind: "path"; path: string } | { kind: "ssh"; host: string; path: string };
export interface BackupRecord {
  id?: string;
  title: string;
  type: "archive" | "mirror" | "restic";
  sources: string[];
  dest: BackupDest;
  schedule: { daily?: string; weekly?: string };
  exclude: string[];
  keep: Record<string, number>;
  max_gb: number;
}
/** Архів (AH-171): назва, розмір, дата. */
export interface BackupArchive {
  name: string;
  bytes: number;
  time: number;
}
/** Остання перевірка сховища restic (AH-171). */
export interface BackupCheck {
  state: "running" | "done" | "failed" | "unknown";
  started: number;
  finished: number | null;
  ok: boolean | null;
  result: string;
  by: string;
}
export interface BackupSnapshot {
  id: string;
  time: number;
  files: number | null;
  bytes: number | null;
  added: number | null;
  paths: string[];
}
export interface BackupRestore {
  state: "running" | "done" | "failed" | "unknown";
  snapshot: string;
  snapshot_time: number;
  path: string;
  target: string;
  started: number;
  finished: number | null;
  ok: boolean | null;
  result: string;
}
export interface BackupsInfo {
  targets: BackupTarget[];
  restore: BackupRestore | null;
  restore_root: string;
  check?: BackupCheck | null;
  verify?: { running: boolean; warn_days: number; full: { at: number | null; due: boolean } } | null;
  records?: BackupRecord[];
  exclude?: string[];
  defaults?: { keep: Record<BackupRecord["type"], Record<string, number>>; max_gb: Record<BackupRecord["type"], number>; source: string };
}
// Контрольовані оновлення й перезапуски (AH-158).
export interface OpStep {
  id: "snapshot" | "check" | "quiet" | "act" | "wait" | "settle" | "compare";
  title: string;
  state: "pending" | "running" | "done" | "failed" | "skipped" | "unknown";
  note: string;
  at: number | null;
}
export interface OpChange {
  id?: string; name: string;
  was: string;
  now: string;
}
export interface OpReport {
  version: [string, string];
  os: [string | null, string | null];
  states: [number, number];
  newly_unavailable: string[];
  /** AH-293: ті самі сутності за інтеграціями; stuck — інтеграції, що так і не завантажились, коли стеження скінчилось. */
  groups?: { id: string | null; name: string; entities: string[]; typical: number | null; slow: boolean }[]; stuck?: string[];
  came_back: number;
  entries: OpChange[];
  automations: OpChange[];
  addons: OpChange[];
  addon_versions: OpChange[];
  worse: number;
  /** AH-290: скільки з «гіршого» повернулось уже після звіту. */
  recovered?: number;
}
export type OpKind = "core" | "os" | "supervisor" | "software" | "host" | "addon" | "entry" | "pc";
export interface OpRun {
  id: string;
  op: "update" | "restart";
  kind: OpKind;
  title: string;
  target: string;
  by: string;
  started: number;
  finished: number | null;
  state: "running" | "done" | "warn" | "failed" | "unknown";
  result: string;
  from: string | null;
  to: string | null;
  report: OpReport | null;
  /** AH-290: до якого часу Mozok ще стежить за звітом із погіршеннями; що повернеться — зникне з нього. */
  follow_until?: number;
  /** AH-171: ядро перезапускалось під час прогону, і його продовжено. */
  resumed?: boolean;
  steps: OpStep[];
}
export interface OpsInfo {
  current: OpRun | null;
  runs: OpRun[];
}
export interface OpPlan {
  op: "update" | "restart";
  kind: OpKind;
  risk: Risk;
  /** Як питати людину (AH-242): одразу, одне підтвердження чи ввести назву цілі. */
  ask?: "none" | "click" | "type";
  title: string;
  target: string;
  name: string;
  from?: string | null;
  to?: string | null;
  backup?: boolean;
  restart_after?: boolean;
}
export interface OpsTargets {
  addons: { slug: string; name: string; state: string; version: string }[];
  entries: { id: string; domain: string; title: string; state: string }[];
  supervisor: boolean; pc: boolean;
}
export type OpRequest = { update: string } | { restart: "core" | "host" | "addon" | "entry" | "pc"; target?: string };
