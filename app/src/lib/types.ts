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
export interface McpServer {
  name: string;
  state: "ok" | "auth" | "fail" | "off" | "pending" | "unknown";
  status: string; // текст стану від CLI
  transport: string;
  target: string;
  scope: "user" | "local" | "project" | "plugin" | null;
  editable: boolean;
  removable: boolean;
  can_login: boolean;
  command: string;
  args: string[];
  url: string;
  env: string[]; // лише назви; значень інтерфейс не отримує
  headers: string[];
  args_hidden?: boolean;
  url_hidden?: boolean;
  login?: { started: number; done: number | null; ok: boolean | null; text: string };
}
export interface McpInfo {
  available: boolean;
  servers: McpServer[];
  checked: number | null;
  transports: string[];
  scopes: string[];
  cwd: string;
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
// Профіль дому й плагіни (AH-159)
export interface Features { home?: boolean; supervisor: boolean; collector: boolean; jarvis: boolean; model: boolean; backups: boolean; jobs: boolean; setup?: boolean; network?: boolean; helper?: string | null; agents?: boolean; demo?: boolean }
// Мережа (AH-181): поля, яких роутер не знає, — null
export interface NetRadio { band: string; channel: number | null; width: number | null; power: number | null; power_mode: string | null; min_signal: number | null; busy: number | null; clients: number | null }
export interface NetDevice {
  id: string; name: string; kind: "gateway" | "ap" | "switch" | "other"; model: string; ip: string | null; state: "online" | "busy" | "offline";
  uptime: number | null; version: string; update: string | null; clients: number | null; radios: NetRadio[];
}
export interface NetClient {
  id: string; name: string; ip: string | null; wired: boolean; device: string | null; port: string | null; band: string | null; channel: number | null;
  signal: number | null; uptime: number | null; pinned: string | null; network: string | null; vendor: string; device_name?: string | null;
}
export interface NetWan { id: string; name: string; up: boolean; ip: string | null; latency: number | null; availability: number | null; speed: number | null }
export interface NetRouter {
  id: string; type: string; type_title: string; url: string; user: string; name: string; model: string; version: string; caps: string[];
  error: string; at: number | null; plain: boolean; devices: NetDevice[]; clients: NetClient[]; wan: NetWan[];
}
export interface NetTrouble { id: string; router: string; name: string; drops: number; weak: number; online: boolean; signal: number | null; reason: string }
export interface NetIgnored { id: string; name: string; comment: string; at: number | null; by: string; drops: number; dropping: boolean; online: boolean | null }
export interface SecurityInfo {
  findings: { id: string; state: "warn" | "note" | "ok"; title: string; detail: string; device?: string }[];
  gaps: { title: string }[]; at: number | null; new: number; settle_days: number;
}
export interface BatteryRow { id: string; name: string; area: string; level: number | null; state: "now" | "soon" | "later" | "ok"; days: number | null; replaced: number | null; type: string; charge?: boolean }
export interface DeviceHealthInfo {
  batteries: BatteryRow[]; silent: { id: string; name: string; area: string; since: number; battery: boolean; level: number | null; flat: boolean; charge?: boolean }[];
  links: { id: string; name: string; area: string; lqi: number; before: number | null; worse: boolean }[];
  buy: { type: string; n: number; names: string[] }[]; muted: { id: string; name: string; at: number | null }[]; gaps: { title: string }[]; at: number | null;
}
export interface NetType { id: string; title: string; fields: string[]; labels?: Record<string, string>; hint: string }
export interface NetInfo { routers: NetRouter[]; types: NetType[]; trouble: NetTrouble[]; ignored?: NetIgnored[]; trouble_at: number | null; features?: Features }
export interface NetEvent { at: string; kind: "connected" | "disconnected" | "roamed" | "device" | "other"; device_name?: string; to_name?: string; signal?: number; lasted?: number }
export interface NetDiagnosis {
  client: NetClient; online: boolean; drops: number; roams: number; days: number; own_log: boolean;
  findings: { level: "cause" | "warn" | "info" | "ok"; title: string; detail: string }[]; events: NetEvent[]; ignored?: NetIgnored | null;
}
// Майстер першого запуску (AH-183)
export interface SetupVm { path: string; name: string; running: boolean; ha: boolean; memory_mb: string; network: string }
/** Що небезпечно вмикати (AH-256): кандидати за назвами й записи списку, закритого від агентів. */
export interface ProtectInfo {
  groups: { id: string; title: string }[];
  candidates: { id: string; name: string; group: string; protected: boolean; by_pattern: boolean; new: boolean }[];
  extra: { pattern: string; name: string; exact: boolean; matches: number | null }[];
  reviewed: number | null; new: number; protected: number; error: string | null; broken: boolean;
  /** lost — записів у файлі не прочитано; hidden — кандидатів не вмістилось; stale — записів, яким зараз нічого не відповідає. */
  lost: number; hidden: number; stale: number;
  /** unsigned — список змінено не через Mozok; vanished — його файл зник; sealed — файл із печаткою; over — записи config.yaml понад межу. */
  unsigned?: boolean; vanished?: boolean; sealed?: boolean; over?: string[]; digest?: string;
}
export interface SetupStep {
  id: "agent" | "home" | "vm" | "protect" | "heartbeat" | "autostart" | "alerts" | "assistant";
  title: string; summary: string; detail: string; optional: boolean;
  state: "done" | "todo" | "error" | "skipped" | "wait" | "na";
  installed?: boolean; signed_in?: boolean; codex?: { installed: boolean; signed_in: boolean; checking: boolean; note: string }; ready?: boolean | string[]; // агент; ready — ще й помічник
  vms?: SetupVm[]; chosen?: string; found?: boolean; job?: { state: "running" | "done" | "failed"; detail: string; pct: number } | null; // машина
  options?: string[];                                                           // серцебиття: служби notify.*
  by_link?: boolean;                                                            // CLI стоїть на сервері без браузера
  missing?: string[]; name?: string;                                            // помічник
}
export interface PreflightItem {
  id: "machine" | "sandbox" | "agent" | "ports" | "home" | "disk" | "antivirus"; title: string; state: "ok" | "info" | "warn" | "bad"; detail: string; note?: string;
  fix?: { label: string; action?: string; params?: Record<string, unknown>; step?: SetupStep["id"] };
}
/** Що у файлі профілю (AH-218) — без ключів. Рядки «назва → куди, якою командою чи який дозвіл». */
export interface ProfileSummary {
  app: string; made: number | null; home: string; routers: string[]; backups: string[]; jobs: string[]; errands: string[];
  rules: string[]; plugins: string[]; protected: number; telegram: boolean; secrets: number;
  free_jobs: string[]; mqtt: string; checks: string[]; ignored: string[]; chat: string; errand_allow: string;
  voice: string; muted: string[]; errand_rules: string[];
}
export interface SetupInfo {
  fresh?: boolean;                 // тут ще нічого не налаштовано: можна прийняти профіль з іншого комп'ютера
  moving?: boolean;                // профіль прийнято, він чекає перезапуску ядра
  cancelled?: boolean;             // його вже скасовано: перезапуск лише поверне все, як було
  preflight?: { state: "ok" | "warn" | "bad"; items: PreflightItem[]; problems: number };
  active: boolean; steps: SetupStep[]; next: SetupStep["id"] | null; left: number; focus: SetupStep["id"] | null;
  chat: string | null; terminal: string | null; terminal_for?: string; tested: number | null; result?: string; demo?: { state: "off" | "starting" | "on"; error: string } | null;
  pair: { bot: string; code: string; private: boolean; found: string | null } | null;
}
export interface HomeInfo {
  configured: boolean; url: string; kind: "os" | "supervised" | "container" | "core" | null; kind_title: string; name: string;
  version: string; admin: boolean | null; own_token: boolean; login?: boolean; refused?: string; supervisor: boolean; token_page: string; features: Features;
}
export interface HomeLogin { state: "none" | "waiting" | "checking" | "done" | "error"; error: string; open?: string; url?: string; opened?: boolean }
export interface FoundHome { url: string; name: string; version: string }
export type OpRequest = { update: string } | { restart: "core" | "host" | "addon" | "entry" | "pc"; target?: string };

// Дані (AH-160): модель будинку, колектор, база.
export interface ModelArea {
  id: string;
  name: string;
  kind: string;
  risk: string;
  devices: number;
  entities: number;
  roles: Record<string, number>;
}
export interface ModelDiffItem {
  id: string;
  name: string;
  zone?: string;
  role?: string;
  was?: string;
  now?: string;
}
export interface ModelCheck {
  at: number;
  total: number;
  added: ModelDiffItem[];
  removed: ModelDiffItem[];
  moved: ModelDiffItem[];
  rerole: ModelDiffItem[];
  areas_new: string[];
  areas_gone: string[];
  devices_added: number;
  devices_removed: number;
}
export interface ModelInfo {
  available: boolean;
  root: string;
  changed?: number | null;
  floors: { id: string; name: string; level: number | null; areas: ModelArea[] }[];
  presence?: { ok: number; unavailable: number; missing: number } | null;
  totals: { areas?: number; devices?: number; entities?: number; roles?: Record<string, number> };
  check: ModelCheck | null;
  busy: boolean;
}
export interface ModelEntity {
  id: string;
  name: string;
  zone: string;
  zone_name: string;
  role: string;
  dc: string | null;
  device: string;
  ha: "ok" | "unavailable" | "missing" | "unknown";
}
export interface CollectorInfo {
  enabled: boolean;
  installed?: boolean; // чи є в теці дому програма, яка збирає події
  health: string | null;
  last_error: string | null;
  telemetry: Record<string, number | boolean | null | Record<string, number>>; // skips — причини відсіву: причина → скільки
  paused: { paused: boolean; by: string; at: number } | null;
  settings: {
    retention_days: number | null; cap_gb: number | null; free_floor_gb: number | null; heartbeat_sec: number | null;
    flush_sec: number | null; backfill_max_sec: number | null; roles: string[]; energy: number; extra_domains: string[];
    bands?: Record<string, number>;
  };
  hourly: { t: number; n: number }[];
}
export interface StoreInfo {
  dir: string;
  files: number;
  bytes: number;
  other_bytes: number;
  oldest: string | null;
  newest: string | null;
  days_count: number;
  today_bytes: number;
  avg_day_bytes: number;
  days: { day: string; bytes: number }[];
  free_bytes: number | null;
  disk_bytes: number | null;
  retention_days: number | null;
  cap_bytes: number | null;
  free_floor_bytes: number | null;
  year_bytes: number | null;
  verified?: StoreVerify | null;
  verifying?: boolean;
  export_dir?: string;
}
// AH-172
export interface StoreVerify {
  at: number; files: number; records: number; bytes: number; ok: boolean;
  bad: { file: string; error: "read" | "json" | "empty"; detail?: string }[];
  missing_days: string[];
}
export interface StoreExport { file: string; dir: string; records: number; bytes: number }
export interface ZoneEntity { id: string; name: string; role: string; ha: "ok" | "unavailable" | "missing" | "unknown" }
export interface ModelZone {
  id: string; name: string; kind: string; risk: string;
  devices: { name: string; model: string; entities: ZoneEntity[] }[];
  loose: ZoneEntity[];
}
export interface CollectorTunables { roles: string[]; extra_domains: string[]; retention_days: number | null; bands: Record<string, number> }
export interface CollectorSettings {
  current: CollectorTunables; defaults: CollectorTunables; changed: string[];
  roles_known: string[]; domains_known: string[];
  limits: { retention_days: [number, number]; bands: Record<string, [number, number]> };
}
export type CollectorPatch = Partial<CollectorTunables> | { reset: true };
export interface CollectorPlan {
  clean: Partial<CollectorTunables>; risk: "safe" | "confirm" | "dangerous"; dropped: string[];
  purge: { files: number; bytes: number; of_files: number; keeps_from: string | null } | null;
  retention: { was: number | null; now: number | null };
}
export interface CollectorSettingsResult { settings: CollectorSettings; collector: CollectorInfo }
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
/** Доручення агентові за розкладом (AH-203). */
/** Роль агента (AH-235): що розмові можна взагалі, незалежно від дозволів. */
export interface AgentRole { id: string; title: string; note: string; hidden?: boolean }
export interface Errand {
  role?: string; provider?: string;
  id: string; title: string; prompt: string; daily?: string | null; weekly?: string | null; cwd: string; model: string; effort: string;
  budget: ChatBudget; next?: number | null; paused: boolean; running: boolean; chat: string | null; by?: string | null; allow?: string[];
  telegram?: boolean; telegram_last?: { error: string }; // AH-243
  last?: { at: number; ok: boolean | null; note: string; chat?: string } | null;
}
export interface ErrandsInfo {
  items: Errand[]; max: number; models: string[]; efforts: string[]; default_cwd: string;
  budget_max: Required<ChatBudget>; default_budget: ChatBudget; max_prompt: number; keep: number; opened?: string | null;
  allow_policy?: "errand" | "run"; roles?: AgentRole[];
  agents?: { id: string; models: { id: string; title: string; efforts?: string[] }[]; efforts: string[] }[]; agent?: string; // AH-345: хто може виконувати; agent — кого пропонувати новому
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
/** Хто відповідає, коли агента не названо (AH-345): wanted — вибір людини («» — вибирає Mozok), now — хто це зараз. */
export interface AgentChoiceInfo { wanted: string; now: string; installed: string[] }
export interface ChatsInfo {
  budget_max?: Required<ChatBudget>;
  roles?: AgentRole[]; // AH-235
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
export interface HeatInfo {
  days: number[];
  values: (number | null)[][];
}
export interface SliceInfo {
  dimension: string;
  hours: number;
  total: number;
  top: { key: string | null; count: number }[];
}
export interface PatternSide {
  eid: string;
  state: string;
  name: string | null;
  zone: string | null;
  role: string | null;
}
export interface PatternsInfo {
  at: number;
  hours: number;
  candidates: {
    a: PatternSide; b: PatternSide; support: number; p_b_given_a: number; lift: number; median_lag_s: number;
    spatial: string; already_automated: boolean | null;
  }[];
}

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
/** Пам'ять агента (AH-231): places — робочі теки, з якими працює Mozok; listed — чи є запис у переліку, який агент читає на старті. */
export type MemoryItem = { file: string; title: string; description: string; type: string; changed: number; size: number; listed: boolean; text: string };
export type MemoryInfo = {
  places: { id: string; cwd: string; count: number }[]; place: string | null; items: MemoryItem[];
  removed: { id: string; file: string; title: string; at: number }[];
  skipped: number; moved: boolean; long: boolean;       // файли в підтеках; пам'ять перенесено налаштуванням; перелік довший, ніж агент читає
};
export type MemoryRecord = { file: string; title: string; hook: string; description: string; described: boolean; type: string; body: string; sha: string; path: string; listed: boolean; previous: { at: number; body: string; title: string | null; hook: string | null; description: string } | null };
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
