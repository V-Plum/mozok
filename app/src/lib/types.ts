// Типи відповідей ядра: спільні тут, решта — за розділами в types/. Вікно бере все звідси.
export * from "./types/chats";
export * from "./types/data";
export * from "./types/network";
export * from "./types/setup";
export * from "./types/updates";
import type { BudgetStop, FileDiff } from "./types/chats";

export type Health = "ok" | "warn" | "crit" | "unknown";
export type Risk = "safe" | "confirm" | "dangerous";

export interface Item {
  id: string;
  title: string;
  state: Health;
  detail: string;
  actions: string[];
  check: string | null; // перевірка з реєстру, якій належить рядок
  paused: boolean;
}
export interface Group {
  id: string;
  title: string;
  state: Health;
  items: Item[];
  metrics: { label: string; value: number | string }[];
}
/** Рядок вхідної скриньки (AH-209). name і body — чужий вміст (назва розмови, слова агента), без перекладу. */
export interface InboxItem {
  id: string;
  kind: "approval" | "ask" | "done" | "failed" | "alert" | "board" | "unknown"; action?: string; ask?: boolean; who?: string; // board — дошка доручень (AH-234): ask — агент питає, інакше пропозиція
  since?: number;
  approval?: string;
  chat?: string; req?: string; seq?: number; name?: string; body?: string; tool?: string; input?: unknown; question?: boolean; plan?: boolean; diff?: FileDiff; budget?: BudgetStop; opinion?: import("$lib/approvals/opinion").Opinion;
  cut?: boolean; // картка показує не весь запит: погодитись можна лише в розмові
  state?: Health; title?: string; detail?: string; group?: string;
}
export interface Incident {
  id: string; started: number; ended: number | null; open: boolean; cause: string; total: number; healed: number; dropped?: number;
  left: { key: string; message: string }[];
  events: { ts: number; kind: "new" | "resolved"; key: string; message: string; group: string; severity: string }[];
}
export interface SystemState {
  incident?: { id: string; started: number; cause: string; total: number; healed: number } | null;
  /** AH-290: прогін саме перезапускає Home Assistant — пов'язані проблеми не показуються, заголовок каже про перезапуск. */
  hold?: { kind: string; since: number; run: string; title: string; detail: string } | null;
  state: Health;
  problems: number;
  groups: Group[];
  core: { uptime_sec: number };
  mute: { active: boolean; until: number | null };
  approvals?: Approval[];
  adapt?: { order?: string[]; hidden?: string[] } | null; // AH-197: порядок карток, спільний для всіх вікон
  inbox?: InboxItem[]; // AH-209: усе, що чекає на людину
  /** AH-273: що варто побачити в розділі — скільки подій і найважча з них. Розділів без подій тут немає. */
  badges?: Record<string, { n: number; level: "info" | "warn" | "crit" }>;
  at: number;
}
/** Під'єднання агента з іншого комп'ютера: MCP по HTTP (AH-169). */
export interface AgentLink {
  id: string;
  name: string;
  created: number;
  used: number | null;
  ip: string | null;
}
export interface AgentLinksInfo {
  links: AgentLink[];
  enabled: boolean;
  urls: string[];
  /** Порт приймає лише https: агентові потрібен сертифікат сервера. */
  tls?: boolean;
}
/** Сталий дозвіл агентам на дію (AH-168). */
export interface AgentSkills {
  enabled: boolean;
  folder: string;
  skills: { id: string; title: string; summary: string; own: boolean; replaces: boolean; error: string | null }[];
}
export interface ApprovalRule {
  key: string;
  title: string;
  target: string;
  by: string;
  created: number;
  until?: number; // AH-240: тимчасовий дозвіл діє до цього часу
  errands?: boolean; // AH-244: діє й у дорученнях, які агент виконує без власника
}
/** Запит агента, що чекає рішення власника (AH-164). */
export interface Approval {
  granted?: { until?: number; always?: boolean };   // AH-240: що ядро запам'ятало разом із рішенням
  id: string;
  created: number;
  expires: number;
  actor: string;
  tool: string;
  title: string;
  target: string;
  summary: string;
  args?: { params?: unknown }; shown_params?: { name: string; value: string; hidden?: boolean }[]; chat?: string; chat_title?: string; effects?: { note: string }[]; opinion?: import("$lib/approvals/opinion").Opinion; // AH-232: що сталося б, за станом на created; AH-236: друга думка
  risk: Risk;
  rule?: { key: string; title: string; target: string } | null;
  state: "pending" | "approved" | "done" | "failed" | "denied" | "expired" | "unknown";
  ok: boolean | null;
  result: string | null;
}
export interface ActionDef {
  id: string;
  title: string;
  risk: Risk;
  summary: string;
  target: string;
  running: boolean;
}
/** Схвалення з Telegram (AH-170); порожній об'єкт — агентів вимкнено. */
/** AH-197: чим цей Mozok відрізняється від стандартного. */
export interface AdaptInfo {
  standard: boolean; forced: boolean; changed: boolean; off?: boolean; note: string;
  sections: { id: string; title: string; diff: { title: string }[]; by?: string; at?: number; why?: string }[];
  snaps: { id: string; at: number; by: string; title: string }[];
}
export interface TgApproveInfo {
  configured?: boolean; enabled?: boolean; bot?: string | null; owner?: string | null; delay?: number; chats?: boolean; error?: string;
  pair?: { bot: string; code: string; found: string | null } | null;
}
export interface TelegramInfo {
  configured: boolean;
  source: "app" | "legacy" | "none";
  token_hint: string;
  chat_id: string;
  route: "ha" | "direct";
  bot: string | null;
  secure_store: boolean;
}
export interface Job {
  id: string;
  title: string;
  summary: string;
  kind: "native" | "wintask" | "service"; // AH-177 core: service — постійна служба, яку тримає ядро
  /** Хто веде завдання з двома подобами: ядро чи Планувальник Windows; null — подоба одна. */
  mode?: "native" | "wintask" | null;
  /** Служба: процес зараз живий. */
  alive?: boolean;
  /** Пропущений запуск стоїть у черзі на надолуження. */
  catch_up?: boolean;
  category: "trap" | "schedule" | "service";
  risk: Risk;
  watch: boolean;
  can_run: boolean;
  schedule: string;
  paused: boolean;
  running: boolean;
  last: number | null;
  last_ms: number | null;
  next: number | null;
  state: Health;
  result: string;
  has_log: boolean;
}
// AH-177 core: служби, які може вести ядро (рядки завдань категорії service з двома подобами).
export interface ServicesInfo {
  services: (Job & { enabled: boolean })[];
  ok?: boolean;
  result?: string;
}
export interface JournalEntry {
  ts: number;
  actor: string;
  action: string;
  ok: boolean | null; // null — невідомо: ядро зупинилось посеред дії
  result: string;
}
export interface WebSession {
  id: string;
  name: string;
  created: number;
  seen: number;
  ip: string;
  agent: string;
  /** Сповіщення на пристрій увімкнено (AH-210). */
  push?: boolean;
  can_act: boolean;
  /** AH-257: view — перегляд; act — ще й дії; full — ще й розмови та термінал агентів; ask — лише стан і запитання до агента (AH-325). Старіше ядро поля не віддає. */
  level?: "view" | "act" | "full" | "ask";
  /** Браузер власника, що ввійшов за посиланням із консолі (AH-317): рівень йому не змінюють. */
  owner?: boolean;
  /** Чи востаннє пристрій прийшов шифрованим каналом; null — після запуску ядра ще не приходив. */
  secure?: boolean | null;
}
export interface WebAccessInfo {
  enabled: boolean;
  port: number;
  listening: boolean;
  error: string;
  host: string;
  urls: string[];
  named_url?: string;
  /** Шифрування порту (AH-187): key — короткий ключ сервера, plain — чи приймати HTTP. */
  tls?: { on: boolean; plain: boolean; error: string; changed: boolean; key: string; named: boolean } | null;
  code: { code: string; until: number; level?: WebSession["level"] } | null;
  /** Рівень, який вікно пропонує для нового пристрою (AH-257). */
  default_level?: "view" | "act" | "full";
  /** Що з файлів доступу змінено не через Mozok і тому не діє (AH-287). */
  changed?: ("sessions" | "settings")[];
  sessions: WebSession[];
}
export interface AgentProvider {
  id: "claude" | "codex" | "shell" | "custom";
  title: string;
  available: boolean;
  restores: boolean;
  summary: string;
}
/** Стан сесії Claude Code, як його повідомляє сам CLI (рядок стану й хуки). */
export interface AgentStatus {
  model: { id: string | null; name: string | null } | null;
  effort: string | null;
  mode: string | null; // режим дозволів
  fast: boolean;
  context: { pct: number | null; size: number | null; tokens: number | null } | null;
  working: boolean;
  since: number | null;
  attention: { text: string; type: string; at: number } | null;
  subagents: { id: string; type: string; started: number }[];
  tasks: number; // інші фонові завдання
  updated: number | null;
}
export interface AgentLimit {
  id: string; // five_hour, seven_day, …
  used: number;
  resets_at: number | null;
  expired: boolean;
}
export interface AgentSession {
  id: string;
  title: string;
  kind: "jarvis" | "tab";
  provider: string;
  cwd: string;
  session: string | null; // сталий id розмови (Claude Code)
  alive: boolean;
  missing?: boolean;
  pid: number | null;
  started: number;
  ended: number | null;
  exit_code: number | null;
  last_output?: number;
  restores?: boolean;
  model?: string; // вибране для запуску; "" — типове
  effort?: string;
  mode?: string;
  status?: AgentStatus | null;
}
export interface AgentsInfo {
  host: { ok: boolean; url: string; pid: number | null; started: number | null };
  providers: AgentProvider[];
  sessions: AgentSession[];
  max_tabs: number;
  jarvis: { paused: boolean; in_host: boolean; name?: string | null };
  options: { models: string[]; efforts: string[]; modes: string[]; cwd?: string };
  limits: { items: AgentLimit[]; updated: number | null } | null;
  opened?: string;
  changed?: string[];
}

// Профіль дому й плагіни (AH-159)
export interface Features { home?: boolean; supervisor: boolean; collector: boolean; jarvis: boolean; model: boolean; backups: boolean; jobs: boolean; setup?: boolean; network?: boolean; helper?: string | null; agents?: boolean; demo?: boolean }
// «Пульс дому» (AH-173).
export type Series = (number | null)[] | null;
export interface VitalsInfo {
  at: number;
  t0: number;
  step: number;
  ha: boolean;
  power: {
    unit: string; load: number | null; grid: number | null; solar: number | null; has_solar: boolean;
    load_series: Series; grid_series: Series; solar_series: Series; load_kwh_24h: number | null;
  } | null;
  battery: { soc: number | null; power: number | null; series: Series } | null;
  car: { name: string; level: number | null; charging: string | null; series: Series } | null;
  weather: { condition: string; temp: number | null; humidity: number | null } | null;
  people: { name: string; home: boolean }[];
  lights_on: { on: number; total: number } | null;
  machine: {
    cpu: number | null; mem: number | null; mem_total: number | null; disk: number | null; disk_free: number | null;
    disk_total: number | null; t0: number; step: number; cpu_series: Series; mem_series: Series;
  } | null;
  health: { t0: number; t1: number; state: string; problems: number }[];
}

/** Що зараз працює і чи система на паузі (AH-177) — для вікна виходу й меню трея. */
export interface ActivityInfo {
  busy: { kind: string; title: string }[];
  hold_until: number | null;
}

/** Голос (AH-196). */
export interface VoiceProvider {
  id: string; title: string; needs_key: boolean; has_key: boolean; note: string; error: string;
  engines: { id: string; title: string }[]; voices?: { id: string; title: string }[];
}
export interface VoiceInfo {
  enabled: boolean; target: string; targets: { id: string; title: string }[]; language: string; reply_chars: number; words: string[];
  stt: { provider: string; engine: string; providers: VoiceProvider[] };
  tts: { provider: string; engine: string; voice?: string; providers: VoiceProvider[] };
}
export interface VoiceTurn { id: string; state: "hearing" | "queued" | "thinking" | "speaking" | "done" | "failed"; heard: string; reply: string; error: string; audio: boolean; cut: boolean }
/** Налаштування голосу на цьому комп'ютері: їх тримає оболонка, не сервер. */
export interface VoiceLocal {
  settings: { hotkey: { enabled: boolean; keys: string; mode: "hold" | "toggle" }; wake: { enabled: boolean; phrase: string; sensitivity: number }; mic: string; sounds: boolean };
  mics: string[]; mic_default: string | null; hotkey_error: string; wake_available: boolean; wake_error: string; phase: string;
}
/** Підсумок дій агентів (AH-238): n — скільки (для файлів — різних файлів); result перекладає ядро, text — як є. */
export type AgentLogGroup = {
  kind: string; n: number; failed: number; more: number;
  items: { t: number; ok: boolean | null; who: string; title?: string; target?: string; result?: string; text?: string; note?: string; chat?: string; request?: { summary: string; state: string; at: number | null } }[];
};
export type AgentLogInfo = { days: { day: string; groups: AgentLogGroup[] }[]; week: AgentLogGroup[]; chats: Record<string, string>; cut?: boolean };

/** Журнал змін автоматизацій, скриптів і сцен (AH-205). after_ts — коли востаннє бачили попередній текст. */
export type HaChangeRow = { id: string; ts: number; after_ts: number | null; what: "created" | "changed" | "deleted"; who: string; kind: string; entity: string; name: string };
export type HaChangesInfo = { items: HaChangeRow[]; more: number; since: number | null; at: number | null; ready: boolean; error: string };
export type HaChangeDetail = { id: string; lines: string[]; more: number; why: string; parts?: string[]; undo: { base: string; delete: boolean; later: boolean; lines: string[]; more: number } | null };
