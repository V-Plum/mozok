// Зв'язок з ядром: стан приходить живим каналом (WebSocket), дії йдуть запитами.
import { invoke } from "@tauri-apps/api/core";
import { deviceKey, deviceSocket, keepDeviceKey } from "./deviceKey";
import { lang, t } from "./i18n.svelte";
import { inShell, isClient } from "./shell.svelte";
import type { ErrandsInfo, ActionDef, AgentLink, AgentLinksInfo, AgentsInfo, AgentSkills, Approval, ApprovalRule, BackupSnapshot, BackupsInfo, CollectorInfo, Job, JournalEntry, McpInfo, ModelEntity, ModelInfo, OpPlan, OpRequest, OpsInfo, OpsTargets, PatternsInfo, SliceInfo, ChatsInfo, ChatView, HeatInfo, StoreInfo, SystemState, TelegramInfo, UpdatesInfo, VitalsInfo, WebAccessInfo, ActivityInfo, ServicesInfo, ProfileSummary } from "./types";

/** Вікно застосунку на самому сервері: токен ядра дає оболонка. */
export const inTauri = inShell && !isClient;
// Три способи запуску: вікно застосунку (токен дає оболонка), розробка (?core=…&token=…)
// і пристрій домашньої мережі (браузер або вікно клієнта) — сторінку роздає саме ядро, вхід за сеансом (cookie).
const devCore = typeof location !== "undefined" ? new URLSearchParams(location.search).get("core") : null;
export const isWeb = typeof window !== "undefined" && !inTauri && devCore === null;

/** Відмова ядра з текстом для людини (code: view_only, local_only…). */
export class ApiError extends Error {
  constructor(public status: number, public text: string, public code = "", public data: Record<string, unknown> = {}) {
    super(text || String(status));
  }
}
/** Текст помилки для підказки: відповідь ядра, а якщо її немає — запасний текст. */
export function why(e: unknown, fallback: string): string {
  return e instanceof ApiError && e.text ? e.text : fallback;
}

type WebLevel = NonNullable<import("./types").WebSession["level"]>;
export const core = $state({
  online: false,
  seen: false, // чи вже є що сказати про ядро: воно відповідало або мовчить довше, ніж триває запуск
  state: null as SystemState | null,
  actions: {} as Record<string, ActionDef>,
  running: {} as Record<string, boolean>,
  features: null as import("./types").Features | null, // null — ще не знаємо: показуємо все
  info: { url: "", token_file: "" },
  // Що не так із ядром, якщо оболонка це знає (AH-261): port — порт тримає чужа програма; hung — зависло, перезапускається;
  // crash — не запускається (crash — запис ядра «чому»).
  problem: "" as "" | "port" | "hung" | "crash" | "launch", crash: "",
  rollback: "", // версія, до якої можна повернутись: ядро не запускається саме після оновлення (AH-280)
  // Браузер у мережі: paired null — ще не знаємо, false — потрібен код під'єднання.
  // level (AH-257): view — перегляд; act — ще й дії; full — ще й розмови та термінал агентів;
  // ask (AH-325) — лише запитання до агента, для Home Assistant: сторінки такий пристрій не має.
  web: { paired: null as boolean | null, name: "", can_act: false, level: "view" as WebLevel, host: "" },
  ownerDoor: false, // тут вікна застосунку немає: власник входить браузером за посиланням із консолі (AH-317)
});

/** Що зараз перед очима: відкрита розмова (її запити видно в самій стрічці) і прохання відкрити іншу. */
export const ui = $state({ chat: "", openChat: "", draft: null as { chat: string; text: string } | null });   // draft — невідправлений текст для розмови, яку зараз відкриють

let base = "";
let token = "";
let boot = ""; // мітка запуску ядра: входить у підпис власника (AH-253), тож чужий процес на цьому порту його не використає
let signing = false; // ядро каже, чи чекає підпису (без оболонки або старе — ні)

const LINK_MS = 8000; // на під'єднання; далі — нова спроба
const SILENCE_MS = 20000; // ядро озивається щонайменше раз на 10 с; довша тиша — з'єднання мертве
const STARTUP_MS = 25000; // стільки ядро може підніматись після відкриття вікна: доти це «під'єднуюсь», а не «не відповідає»
const GRACE_MS = 5000; // короткий обрив не показуємо
let uiSeen = "";
/** На сервері оновили інтерфейс — після відновлення зв'язку сторінка перечитується сама. */
async function sameUi(): Promise<boolean> {
  const { ui, owner } = await call<{ ui: string; owner?: boolean }>("/api/v1/web/hello", undefined, LINK_MS).catch(() => ({ ui: "", owner: core.ownerDoor }));
  core.ownerDoor = owner === true;
  if (ui && uiSeen && ui !== uiSeen) {
    location.reload();
    return false;
  }
  uiSeen = ui || uiSeen;
  return true;
}

async function loadInfo() {
  if (isWeb) {
    if (!(await sameUi())) return;
    base = "";
    token = "";
    core.info = { url: location.origin, token_file: "" };
    const me = await call<{ name: string; can_act: boolean; level?: WebLevel; host: string }>("/api/v1/web/me", undefined, LINK_MS);
    // Старіше ядро рівня не знає: там «дії» означали повний контроль.
    core.web = { paired: true, ...me, level: me.level ?? (me.can_act ? "full" : "view") };
    if (core.web.level === "ask") throw new ApiError(401, "", "ask_only"); // далі відмовить кожен запит: показуємо екран із кодом
  } else if (inTauri) {
    const i = await invoke<{ url: string; token: string; token_file: string; problem?: string; crash?: string; rollback?: string }>("core_info");
    base = i.url;
    token = i.token;
    core.problem = i.problem === "port" || i.problem === "hung" || i.problem === "crash" || i.problem === "launch" ? i.problem : "";
    core.crash = i.crash ?? "";
    core.rollback = i.rollback ?? "";
    boot = ""; // ядро могло перезапуститись: мітку спитаємо наново
    core.info = { url: i.url, token_file: i.token_file };
  } else {
    // Перегляд у браузері під час розробки: ?core=http://127.0.0.1:8787&token=…
    const q = new URLSearchParams(location.search);
    base = devCore ?? "http://127.0.0.1:8787";
    token = q.get("token") ?? "";
    core.info = { url: base, token_file: "" };
  }
}

/** Заголовки запиту до ядра; мовою з Accept-Language ядро відповідає. */
function headers(): Record<string, string> {
  const h: Record<string, string> = { "Content-Type": "application/json", "Accept-Language": lang() };
  if (!isWeb) h.Authorization = "Bearer " + token;
  else if (deviceKey()) h["X-Mozok-Device"] = deviceKey();
  return h;
}

const hex = (buf: ArrayBuffer) => [...new Uint8Array(buf)].map((b) => b.toString(16).padStart(2, "0")).join("");

/** Підпис власника (AH-253): токен лежить у файлі, який прочитає будь-яка програма, тож зміни ядро приймає лише
 *  з підписом. Ключ знає оболонка й сторінці його не дає — підписує кожен запит окремо: адресу, тіло, мітку запуску. */
async function ownerSign(method: string, path: string, body?: string | Blob, signal?: AbortSignal): Promise<string> {
  if (!inTauri) return "";
  if (!boot) {
    const d = await (await fetch(base + "/api/v1/boot", { headers: headers(), signal })).json().catch(() => ({}));
    boot = typeof d.boot === "string" ? d.boot : "";
    signing = d.signed === true;
  }
  if (!signing) return "";
  const u = new URL(base + path); // у тому вигляді, в якому адресу надішле браузер
  const bodySha = body instanceof Blob ? hex(await crypto.subtle.digest("SHA-256", await body.arrayBuffer())) : null;
  return invoke<string>("owner_sign", { boot, method, target: u.pathname + u.search, body: typeof body === "string" ? body : null, bodySha });
}

/** Запит до ядра. У вікні застосунку — з підписом власника; пристрій із мережі ходить під своїм сеансом. */
async function send(path: string, init: { body?: string | Blob; type?: string | null; signal?: AbortSignal } = {}): Promise<Response> {
  const method = init.body === undefined ? "GET" : "POST";
  const go = async () => {
    const h = headers();
    if (init.type === null) delete h["Content-Type"];
    else if (init.type) h["Content-Type"] = init.type;
    const s = await ownerSign(method, path, init.body, init.signal);
    if (s) h["X-Mozok-Sign"] = s;
    return fetch(base + path, { method, headers: h, body: init.body, signal: init.signal });
  };
  const r = await go();
  if (r.status !== 403 || !inTauri) return r;
  const why = await r.clone().json().catch(() => ({}));
  if (why.code !== "owner_key") return r;
  boot = ""; // ядро перезапускалось між запитами: нова мітка, друга спроба
  return go();
}

/** Текст відмови: у вікні застосунку «лише з вікна Mozok» означає, що ядро запущене не цим вікном. */
function refusal(r: Response, data: { error?: unknown; code?: string }): string {
  if (inTauri && data.code === "owner_key") return t("Це ядро запущене не цим вікном Mozok, тому змін від нього не приймає. Вийдіть із Mozok через значок біля годинника й запустіть його знову.");
  return typeof data.error === "string" && r.status !== 401 ? data.error : "";
}

/** `ms` — скільки чекати: без межі запит, що пішов у мертве з'єднання (телефон змінив мережу), висить хвилинами. */
export async function call<T>(path: string, body?: unknown, ms = 0): Promise<T> {
  const r = await send(path, { body: body === undefined ? undefined : JSON.stringify(body), signal: ms ? AbortSignal.timeout(ms) : undefined });
  if (!r.ok) {
    const data = await r.json().catch(() => ({}));
    throw new ApiError(r.status, refusal(r, data), data.code ?? "", data);
  }
  return r.json();
}

async function loadActions() {
  const { actions } = await call<{ actions: ActionDef[] }>("/api/v1/actions", undefined, LINK_MS);
  core.actions = Object.fromEntries(actions.map((a) => [a.id, a]));
}

let reopen: (() => void) | null = null;

/** Мову змінено: перечитати дії й відкрити живий канал заново, щоб ядро відповідало новою мовою. */
export function relang(): void {
  reopen?.();
}

export function connect(): () => void {
  let ws: WebSocket | null = null;
  let stopped = false;
  let timer: ReturnType<typeof setTimeout>; // наступна спроба
  let dog: ReturnType<typeof setTimeout>; // тиша в каналі
  let grace: ReturnType<typeof setTimeout> | undefined;
  let heard = 0; // коли ядро озивалося востаннє
  let gen = 0; // покоління з'єднання: відповіді й закриття старого каналу ігноруються

  const open = async () => {
    if (stopped) return;
    clearTimeout(timer);
    const mine = ++gen;
    try {
      await loadInfo(); // токен перечитується щоразу: ядро могло створити його наново
      await loadActions();
      if (stopped || mine !== gen) return;
      const sock = isWeb
        ? deviceSocket("/api/v1/events?lang=" + lang())
        : new WebSocket(base.replace(/^http/, "ws") + "/api/v1/events?token=" + encodeURIComponent(token) + "&lang=" + lang());
      ws = sock;
      // Мертвий канал сам не закриється: «close» чекає на відповідь, якої не буде. Тому не чекаємо onclose.
      const listen = (ms: number) => {
        clearTimeout(dog);
        dog = setTimeout(() => { if (mine === gen) lost(); }, ms);
      };
      listen(LINK_MS);
      sock.onmessage = (e) => {
        if (mine !== gen) return;
        heard = Date.now();
        listen(SILENCE_MS);
        const m = JSON.parse(e.data);
        if (m.type === "state") {
          clearTimeout(grace);
          grace = undefined;
          core.state = m.state;
          core.online = true;
          core.seen = true;
        } else if (m.type === "me" && isWeb) {
          // Власник змінив рівень цього пристрою: кнопки з'являються й зникають без перезавантаження сторінки.
          core.web.level = m.level;
          core.web.can_act = m.level !== "view";
        }
      };
      sock.onclose = () => {
        if (mine === gen) lost();
      };
    } catch (e) {
      if (mine !== gen) return;
      if (isWeb && !isClient && e instanceof ApiError && e.code === "tls_only" && location.protocol === "http:") {
        location.replace(location.href.replace(/^http/, "https")); // сервер більше не приймає з'єднань без шифрування; вікно клієнта переведе оболонка
        return;
      }
      if (isWeb && e instanceof ApiError && e.status === 401) {
        // Пристрій не під'єднано (або його відкликали): показуємо екран з кодом і чекаємо.
        clearTimeout(grace);
        grace = undefined;
        core.web.paired = false;
        if (e.code !== "ask_only") core.web.level = "view"; // екран із кодом пояснює рівень «запитання», лише доки він справді такий
        core.online = false;
        core.state = null;
        return;
      }
      lost();
    }
  };
  /** З'єднання втрачено: пробуємо знову, а «не відповідає» показуємо, лише якщо це не минуло за кілька секунд. */
  const lost = () => {
    const old = ws;
    ws = null;
    gen++;
    clearTimeout(dog);
    clearTimeout(timer);
    old?.close();
    if (stopped) return;
    if (!core.online) core.seen ||= performance.now() > STARTUP_MS;
    else grace ??= setTimeout(() => { grace = undefined; core.online = false; }, GRACE_MS);
    timer = setTimeout(open, core.online ? 300 : 2000);
  };
  reopen = () => {
    if (stopped) return;
    clearTimeout(timer);
    clearTimeout(dog);
    const old = ws;
    ws = null;
    open(); // нове покоління; старий канал закриється тихо, без «ядро не відповідає»
    old?.close();
  };
  // Вкладка прокинулась або телефон змінив мережу: не чекаємо, поки тиша стане підозрілою.
  const wake = () => {
    if (document.visibilityState === "visible" && core.web.paired !== false && Date.now() - heard > 5000) reopen?.();
  };
  const switched = () => { if (core.web.paired !== false) reopen?.(); };
  document.addEventListener("visibilitychange", wake);
  addEventListener("online", switched);
  open();
  return () => {
    stopped = true;
    reopen = null;
    gen++;
    clearTimeout(timer);
    clearTimeout(dog);
    clearTimeout(grace);
    document.removeEventListener("visibilitychange", wake);
    removeEventListener("online", switched);
    ws?.close();
  };
}

export interface RunResult {
  ok: boolean;
  result: string;
}

export async function runAction(id: string, confirmed: boolean, params?: Record<string, unknown>, confirm?: string): Promise<RunResult> {
  core.running[id] = true;
  try {
    return await call<RunResult>(`/api/v1/actions/${id}/run`, { confirmed, ...(params ? { params } : {}), ...(confirm ? { confirm } : {}) });
  } catch (e) {
    return { ok: false, result: why(e, t("Ядро не відповіло ({e}).", { e: e instanceof Error ? e.message : String(e) })) };
  } finally {
    core.running[id] = false;
  }
}

/** minutes: null — зняти, 0 — до скасування, N — на N хвилин. */
export async function setMute(minutes: number | null): Promise<void> {
  const mute = await call<SystemState["mute"]>("/api/v1/notifications/mute", { minutes });
  if (core.state) core.state.mute = mute;
}

/** Рішення щодо запиту агента. Дозволене ядро виконує саме й повертає підсумок. */
export async function decideApproval(id: string, approve: boolean, always = false, minutes?: number): Promise<Approval> {
  const r = await call<{ pending: Approval[]; decided: Approval }>(`/api/v1/approvals/${encodeURIComponent(id)}`, minutes ? { approve, minutes } : { approve, always });
  if (core.state) core.state.approvals = r.pending;
  return r.decided;
}

export async function updates(refresh = false): Promise<UpdatesInfo> {
  return call<UpdatesInfo>("/api/v1/updates" + (refresh ? "?refresh=1" : ""));
}
/** «Розібрати агентом» (AH-249): ядро відкриває розмову з довідкою про оновлення; повторне натискання — та сама розмова. */
export async function updateReview(id: string): Promise<UpdatesInfo & { opened: string }> {
  return call("/api/v1/updates/review", { id });
}
export async function updateNotes(entity: string): Promise<string> {
  return (await call<{ notes: string }>("/api/v1/updates/notes?entity=" + encodeURIComponent(entity))).notes;
}

export async function vitals(): Promise<VitalsInfo> {
  return call<VitalsInfo>("/api/v1/vitals");
}
export async function dataModel(): Promise<ModelInfo> {
  return call<ModelInfo>("/api/v1/data/model");
}
export async function dataEntities(q: string, zone: string, role: string): Promise<{ total: number; items: ModelEntity[] }> {
  const p = new URLSearchParams({ q, zone, role, limit: "200" });
  return call("/api/v1/data/model/entities?" + p);
}
export async function dataModelCheck(): Promise<ModelInfo> {
  return call<ModelInfo>("/api/v1/data/model/check", {});
}
export async function dataModelRegenerate(): Promise<ModelInfo> {
  return call<ModelInfo>("/api/v1/data/model/regenerate", { confirmed: true });
}
export async function dataCollector(): Promise<CollectorInfo> {
  return call<CollectorInfo>("/api/v1/data/collector");
}
export async function dataCollectorPause(paused: boolean): Promise<CollectorInfo> {
  return call<CollectorInfo>("/api/v1/data/collector/pause", { paused, confirmed: true });
}
export async function dataStore(): Promise<StoreInfo> {
  return call<StoreInfo>("/api/v1/data/store");
}
export async function protect(): Promise<import("./types").ProtectInfo> {
  return call("/api/v1/protect");
}
/** Відмітити й зняти (AH-256); будь-яке збереження позначає список переглянутим. */
export async function protectSave(add: string[], release: string[], repair = false, digest = ""): Promise<import("./types").ProtectInfo> {
  // digest — відбиток списку, який людина бачила: приймає вона саме його, а не те, що встигли підкласти після.
  return call("/api/v1/protect", { protect: add, release, ...(repair ? { repair: true, digest } : {}) });
}
export async function home(): Promise<import("./types").HomeInfo> {
  const h = await call<import("./types").HomeInfo>("/api/v1/home");
  core.features = h.features;
  return h;
}
export async function homeFind(): Promise<import("./types").FoundHome[]> {
  return (await call<{ found: import("./types").FoundHome[] }>("/api/v1/home/find", {})).found;
}
export async function homeConnect(body: { url?: string; token?: string; forget?: boolean }): Promise<import("./types").HomeInfo> {
  const h = await call<import("./types").HomeInfo>("/api/v1/home", body);
  core.features = h.features;
  return h;
}
/** Вхід у Home Assistant через браузер (AH-217). */
export const homeLogin = (body: { url: string } | { cancel: true }) => call<import("./types").HomeLogin>("/api/v1/home/login", body);
export const homeLoginState = () => call<import("./types").HomeLogin>("/api/v1/home/login");
/** Мережа (AH-181): роутери, точки, клієнти. Пароль роутера йде лише в один бік. */
export async function network(): Promise<import("./types").NetInfo> {
  return call("/api/v1/network");
}
export async function networkSet(body: { type?: string; url?: string; user?: string; password?: string; id?: string; forget?: string }): Promise<import("./types").NetInfo> {
  const n = await call<import("./types").NetInfo>("/api/v1/network", body);
  if (n.features) core.features = n.features;
  return n;
}
export async function networkFind(): Promise<{ url: string; type: string | null }[]> {
  return (await call<{ found: { url: string; type: string | null }[] }>("/api/v1/network/find", {})).found;
}
export async function networkClient(id: string, days = 3): Promise<import("./types").NetDiagnosis> {
  return call(`/api/v1/network/client?id=${encodeURIComponent(id)}&days=${days}`);
}
export async function networkReconnect(client: string): Promise<string> {
  return (await call<{ result: string }>("/api/v1/network/reconnect", { client })).result;
}
export async function networkIgnore(client: string, ignore: boolean, comment = ""): Promise<import("./types").NetInfo> {
  return call("/api/v1/network/ignore", { client, ignore, comment });
}
/** Вартовий безпеки дому (AH-204): лише читає; «знаю цей пристрій» прибирає знахідку. */
export async function security(): Promise<import("./types").SecurityInfo> {
  return call("/api/v1/security");
}
/** Здоров'я пристроїв (AH-208): батарейки, мовчазні пристрої, слабкі ланки. */
export async function deviceHealth(): Promise<import("./types").DeviceHealthInfo> {
  return call("/api/v1/devices");
}
export async function deviceSet(device: string, what: { type?: string; muted?: boolean; charge?: boolean }): Promise<import("./types").DeviceHealthInfo> {
  return call("/api/v1/devices", { device, ...what });
}
/** Зміни автоматизацій, скриптів і сцен Home Assistant (AH-205). */
export async function haChanges(): Promise<import("./types").HaChangesInfo> {
  return call("/api/v1/ha/changes");
}
export async function haChange(id: string): Promise<import("./types").HaChangeDetail> {
  return call("/api/v1/ha/changes?id=" + encodeURIComponent(id));
}
export async function haRestore(id: string, base: string): Promise<import("./types").HaChangesInfo & { result: string }> {
  return call("/api/v1/ha/changes/restore", { id, base });
}
export async function securityKnown(device: string): Promise<import("./types").SecurityInfo> {
  return call("/api/v1/security/known", { device });
}
export async function networkRestart(router: string, device: string): Promise<string> {
  return (await call<{ result: string }>("/api/v1/network/restart", { router, device })).result;
}
/** Майстер першого запуску (AH-183): стан кроків визначає ядро, вікно лише показує й передає натискання. */
export async function setup(): Promise<import("./types").SetupInfo> {
  return call("/api/v1/setup");
}
export async function setupDo(action: string, params: Record<string, unknown> = {}): Promise<import("./types").SetupInfo> {
  return call("/api/v1/setup", { action, params });
}
/** Під'єднання бота: token + purpose → код; порожнє — перевірити, чи код прийшов; save — зберегти. */
export async function setupTelegram(body: { token?: string; purpose?: "alerts" | "assistant"; save?: boolean; name?: string; cancel?: boolean }): Promise<import("./types").SetupInfo> {
  return call("/api/v1/setup", { telegram: body });
}
export async function chats(): Promise<ChatsInfo> {
  return call<ChatsInfo>("/api/v1/chats");
}
/** Перенесення на інший комп'ютер (AH-218): файл під паролем; ядро пароля не зберігає. */
export async function profileExport(password: string): Promise<{ name: string; data: string; summary: ProfileSummary }> {
  return call("/api/v1/profile/export", { password });
}
export async function profileOpen(data: string, password: string): Promise<{ summary: ProfileSummary }> {
  return call("/api/v1/profile/open", { data, password });
}
export async function profileImport(data: string, password: string, rules: boolean): Promise<{ summary: ProfileSummary; restart: boolean }> {
  return call("/api/v1/profile/import", { data, password, rules });
}
/** restart — перенесення вже починалось: повертає все, як було, лише перезапуск. */
export async function profileCancel(): Promise<{ cancelled: boolean; restart?: boolean }> {
  return call("/api/v1/profile/cancel", {});
}
/** Що зараз працює в ядрі й до якого часу система на паузі (AH-177). */
export async function activity(): Promise<ActivityInfo> {
  return call<ActivityInfo>("/api/v1/activity");
}
/** Пауза всієї системи: завдання не стартують, сповіщення мовчать; 0 — зняти. */
export async function setHold(minutes: number): Promise<ActivityInfo> {
  return call<ActivityInfo>("/api/v1/hold", { minutes });
}
/** Просить ядро коректно завершитись: deliberate — «вийшли свідомо», інакше оболонка підніме його знову. */
export async function shutdownCore(deliberate: boolean): Promise<void> {
  await call("/api/v1/shutdown", { deliberate });
}
/** Доручення агентам за розкладом (AH-203). */
export async function errandsGet(): Promise<ErrandsInfo> {
  return call<ErrandsInfo>("/api/v1/errands");
}
export async function errandsPost(body: Record<string, unknown>): Promise<ErrandsInfo> {
  return call<ErrandsInfo>("/api/v1/errands", body);
}
export async function chatNew(body: { title?: string; cwd?: string; model?: string; effort?: string; mode?: string; snapshot?: boolean; role?: string; provider?: string }): Promise<ChatsInfo> {
  return call<ChatsInfo>("/api/v1/chats", body);
}
/** «Спитати агента про це» (AH-212): ядро відкриває розмову з довідкою й першим питанням. */
export async function chatAbout(kind: "alert" | "journal" | "incident" | "automation", id: string): Promise<ChatsInfo & { opened: string }> {
  return call("/api/v1/chats/about", { kind, id });
}
/** Підказки згадок через @ (AH-226): сутності дому й файли робочої теки розмови. */
export async function mentions(q: string, chat: string): Promise<import("./types").MentionItem[]> {
  return (await call<{ items: import("./types").MentionItem[] }>(`/api/v1/mentions?q=${encodeURIComponent(q)}&chat=${encodeURIComponent(chat)}`)).items;
}
export async function chatView(id: string, after: number, rev?: number, wait = 0): Promise<ChatView> {
  return call<ChatView>(`/api/v1/chats/${id}?after=${after}` + (rev === undefined ? "" : `&rev=${rev}&wait=${wait}`));
}
export async function chatPost(id: string, body: Record<string, unknown>): Promise<ChatView & ChatsInfo> {
  return call<ChatView & ChatsInfo>(`/api/v1/chats/${id}`, body);
}
/** Пошук у словах людини й агента в усіх розмовах (AH-228). */
export async function chatsSearch(q: string): Promise<import("./types").ChatFound[]> {
  return (await call<{ found: import("./types").ChatFound[] }>("/api/v1/chats/search?q=" + encodeURIComponent(q))).found;
}
/** Що робили агенти за день і тиждень (AH-238). */
export async function agentLog(): Promise<import("./types").AgentLogInfo> {
  return call("/api/v1/agents/log");
}
/** Пам'ять агента (AH-231). */
export async function memoryGet(place?: string): Promise<import("./types").MemoryInfo> {
  return call("/api/v1/memory" + (place ? "?place=" + encodeURIComponent(place) : ""));
}
export async function memoryRead(place: string, file: string): Promise<import("./types").MemoryRecord> {
  return call(`/api/v1/memory?place=${encodeURIComponent(place)}&file=${encodeURIComponent(file)}`);
}
export async function memoryPost(body: Record<string, unknown>): Promise<import("./types").MemoryInfo> {
  return call("/api/v1/memory", body);
}
/** Розмова як Markdown; секрети приховує ядро. */
export async function chatExport(id: string): Promise<{ name: string; text: string; messages: number; hidden: number }> {
  return call(`/api/v1/chats/${id}/export`);
}
/** Вкладене зображення розмови (AH-176) — для мініатюри; посилання живе, поки його не відкличуть. */
export async function chatFile(id: string, name: string): Promise<string> {
  const r = await send(`/api/v1/chats/${id}/files/${encodeURIComponent(name)}`, { type: null });
  if (!r.ok) throw new ApiError(r.status, "", "");
  return URL.createObjectURL(await r.blob());
}
export async function dataHeat(days = 7): Promise<HeatInfo> {
  return call<HeatInfo>(`/api/v1/data/heat?days=${days}`);
}
export async function dataSlice(dimension: string, hours: number, zone = "", role = ""): Promise<SliceInfo> {
  return call<SliceInfo>(`/api/v1/data/slice?dimension=${dimension}&hours=${hours}&top=20&zone=${encodeURIComponent(zone)}&role=${encodeURIComponent(role)}`);
}
// AH-172: зона з пристроями, налаштування колектора, цілість і експорт бази
export async function dataZone(id: string): Promise<import("./types").ModelZone> {
  return call(`/api/v1/data/model/zone?id=${encodeURIComponent(id)}`);
}
export async function dataSettings(): Promise<import("./types").CollectorSettings> {
  return call("/api/v1/data/collector/settings");
}
/** Без згоди: або зміну застосовано (applied), або ядро повертає план — що зміниться й що потребує підтвердження. */
export async function dataSettingsTry(patch: import("./types").CollectorPatch): Promise<
  { applied: import("./types").CollectorSettingsResult } | { plan: import("./types").CollectorPlan }> {
  const r = await send("/api/v1/data/collector/settings", { body: JSON.stringify({ patch }) });
  const data = await r.json().catch(() => ({}));
  if (r.ok) return { applied: data };
  if (r.status === 409 && data.plan) return { plan: data.plan };
  throw new ApiError(r.status, refusal(r, data), data.code ?? "");
}
/** Після згоди в діалозі; для скорочення терміну ядро звіряє введене число днів. */
export async function dataSettingsApply(patch: import("./types").CollectorPatch, plan: import("./types").CollectorPlan): Promise<import("./types").CollectorSettingsResult> {
  return call("/api/v1/data/collector/settings", { patch, confirmed: true, confirm: String(plan.retention.now) });
}
export async function dataVerify(): Promise<import("./types").StoreVerify> {
  return call("/api/v1/data/store/verify", {});
}
export async function dataExport(hours: number, zone: string, role: string, format: "csv" | "parquet"): Promise<import("./types").StoreExport> {
  return call("/api/v1/data/store/export", { hours, zone, role, format });
}
export async function dataPatterns(hours: number, automated: boolean, refresh = false): Promise<PatternsInfo> {
  return call<PatternsInfo>(`/api/v1/data/patterns?hours=${hours}${automated ? "&automated=1" : ""}${refresh ? "&refresh=1" : ""}`);
}

export async function ops(): Promise<OpsInfo> {
  return call<OpsInfo>("/api/v1/ops");
}
export async function opsTargets(): Promise<OpsTargets> {
  return call<OpsTargets>("/api/v1/ops/targets");
}
/** План дії без запуску: ядро відповідає 409 і описує, що саме зробить і який це рівень ризику. */
/** Попросити операцію без підтвердження (AH-242): лагодження ядро починає одразу (ops), решта повертає план для діалогу. */
export async function opAsk(req: OpRequest): Promise<{ plan: OpPlan; ops?: undefined } | { ops: OpsInfo; plan?: undefined }> {
  const r = await send("/api/v1/ops", { body: JSON.stringify({ ...req, start: true }) });
  const data = await r.json().catch(() => ({}));
  if (r.status === 409 && data.plan) return { plan: data.plan as OpPlan };
  if (r.ok && Array.isArray(data.runs)) return { ops: data as OpsInfo };
  throw new ApiError(r.status, refusal(r, data), data.code ?? "");
}
/** Запуск після згоди людини в діалозі; для небезпечних дій ядро звіряє введену назву цілі. */
export async function opStart(req: OpRequest, plan: OpPlan): Promise<OpsInfo> {
  return call<OpsInfo>("/api/v1/ops", { ...req, confirmed: true, confirm: plan.target });
}

export async function backups(): Promise<BackupsInfo> {
  return call<BackupsInfo>("/api/v1/backups");
}
export async function backupSnapshots(target: string, refresh = false): Promise<BackupSnapshot[]> {
  return (await call<{ snapshots: BackupSnapshot[] }>(`/api/v1/backups/snapshots?target=${encodeURIComponent(target)}${refresh ? "&refresh=1" : ""}`)).snapshots;
}
/** Відновлення в нову теку; confirm — id знімка, який людина ввела в діалозі. */
/** Архіви на Home Assistant (AH-171): лише перелік. */
export async function backupArchives(target: string, refresh = false): Promise<import("./types").BackupArchive[]> {
  return (await call<{ archives: import("./types").BackupArchive[] }>(`/api/v1/backups/archives?target=${encodeURIComponent(target)}${refresh ? "&refresh=1" : ""}`)).archives;
}
export async function backupRestore(target: string, snapshot: string, path: string): Promise<BackupsInfo> {
  return call<BackupsInfo>("/api/v1/backups/restore", { target, snapshot, path, confirm: snapshot });
}
/** Налаштування копій (AH-179). Послаблення захисту без confirmed повертає перелік наслідків замість зміни. */
export async function backupsSet(body: Record<string, unknown>): Promise<{ info?: BackupsInfo; reasons?: string[] }> {
  try {
    return { info: await call<BackupsInfo>("/api/v1/backups", body) };
  } catch (e) {
    if (e instanceof ApiError && e.data.needs_confirmation) return { reasons: (e.data.reasons as { title: string }[]).map((x) => x.title) };
    throw e;
  }
}
export async function backupProbe(dest: import("./types").BackupDest): Promise<{ ok: boolean; result: string }> {
  return call<{ ok: boolean; result: string }>("/api/v1/backups", { probe: dest });
}

export async function agentLinks(): Promise<AgentLinksInfo> {
  return call<AgentLinksInfo>("/api/v1/agent-links");
}
/** Токен у відповіді — єдиний раз, коли його видно. */
export async function createAgentLink(name: string): Promise<AgentLinksInfo & { created: AgentLink; token: string }> {
  return call("/api/v1/agent-links", { name });
}
export async function revokeAgentLink(id: string): Promise<AgentLinksInfo> {
  return call<AgentLinksInfo>(`/api/v1/agent-links/${encodeURIComponent(id)}`, { revoke: true });
}

export async function agentSkills(): Promise<AgentSkills> {
  return call<AgentSkills>("/api/v1/skills");
}
export async function setAgentSkills(enabled: boolean): Promise<AgentSkills> {
  return call<AgentSkills>("/api/v1/skills", { enabled });
}
export async function approvalRules(): Promise<ApprovalRule[]> {
  return (await call<{ rules: ApprovalRule[] }>("/api/v1/approvals")).rules;
}
/** Дозволи й позначка «файл дозволів змінено не через Mozok, жоден не діє» (AH-287). */
export async function approvalRulesInfo(): Promise<{ rules: ApprovalRule[]; rules_changed?: boolean }> {
  return call<{ rules: ApprovalRule[]; rules_changed?: boolean }>("/api/v1/approvals");
}
/** «Переглянуто»: позначка про змінений файл дозволів зникає, перелік лишається порожнім (AH-287). */
export async function acceptRules(): Promise<{ rules: ApprovalRule[]; rules_changed?: boolean }> {
  return call<{ rules: ApprovalRule[]; rules_changed?: boolean }>("/api/v1/approvals/rules", { accept: true });
}
export async function ruleErrands(key: string, on: boolean): Promise<ApprovalRule[]> {
  return (await call<{ rules: ApprovalRule[] }>("/api/v1/approvals/rules", { key, errands: on })).rules;
}
export async function revokeRule(key: string): Promise<ApprovalRule[]> {
  return (await call<{ rules: ApprovalRule[] }>("/api/v1/approvals/rules", { revoke: key })).rules;
}

export async function incidents(limit = 10): Promise<import("./types").Incident[]> {
  return (await call<{ items: import("./types").Incident[] }>(`/api/v1/incidents?limit=${limit}`)).items;
}

/** AH-270: людина перевірила, чим скінчилась дія, яку застав перезапуск ядра. */
export async function unknownDone(id: string): Promise<void> {
  await call("/api/v1/unknown", { id });
  if (core.state?.inbox) core.state.inbox = core.state.inbox.filter((i) => i.id !== "unknown:" + id);
}
export async function journal(limit = 200): Promise<JournalEntry[]> {
  return (await call<{ entries: JournalEntry[] }>(`/api/v1/journal?limit=${limit}`)).entries;
}

export async function telegram(): Promise<TelegramInfo> {
  return call<TelegramInfo>("/api/v1/notifications/telegram");
}

/** Схвалення запитів агентів у приватному чаті Telegram (AH-170). Порожнє тіло — перевірити, чи прийшов код. */
/** AH-197: шар адаптації. Нове значення дає лише запит агента; звідси — повернути, вимкнути, відкинути. */
export async function adapt(body?: { reset?: string; rollback?: string; standard?: boolean; accept?: boolean }): Promise<import("./types").AdaptInfo> {
  return call("/api/v1/adapt", body);
}

export async function tgApprove(body?: { token?: string; save?: boolean; cancel?: boolean; remove?: boolean; test?: boolean; enabled?: boolean; delay?: number; chats?: boolean }): Promise<import("./types").TgApproveInfo> {
  return call("/api/v1/approvals/telegram", body);
}

/** Зміна налаштувань Telegram. Помилка — з текстом для людини (його дає ядро). */
export async function saveTelegram(
  body: { token?: string; chat_id?: string; route?: string; reset?: boolean },
): Promise<TelegramInfo> {
  let r: Response;
  try {
    r = await send("/api/v1/notifications/telegram", { body: JSON.stringify(body) });
  } catch {
    throw new Error(t("Ядро не відповіло."));
  }
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.error ?? t("Помилка {n}", { n: r.status }));
  return data;
}

/** Пауза або ввімкнення перевірки вартового. */
export async function setCheck(id: string, enabled: boolean): Promise<void> {
  core.state = await call<SystemState>(`/api/v1/checks/${id}`, { enabled });
}

export async function jobs(): Promise<Job[]> {
  return (await call<{ jobs: Job[] }>("/api/v1/jobs")).jobs;
}

/** Запуск ({run: true, confirmed}) або пауза ({paused}) завдання. */
export async function jobAction(
  id: string, body: { run?: boolean; paused?: boolean; confirmed?: boolean },
): Promise<{ ok: boolean; result: string; jobs?: Job[] }> {
  return call(`/api/v1/jobs/${id}`, body);
}

// AH-177 core: постійні служби під наглядом ядра.
export async function services(): Promise<ServicesInfo> {
  return call<ServicesInfo>("/api/v1/services");
}
export async function serviceDo(id: string, op: "start" | "stop" | "restart"): Promise<ServicesInfo> {
  return call<ServicesInfo>("/api/v1/services", { id, op });
}

export async function jobLog(id: string): Promise<string> {
  return (await call<{ log: string }>(`/api/v1/jobs/${id}/log?lines=200`)).log;
}

// ---- Доступ із домашньої мережі ----

/** Браузер: обмін коду з вікна застосунку на сеанс цього пристрою. */
export async function pair(code: string, name: string): Promise<void> {
  const got = await call<{ device_key?: string }>("/api/v1/web/pair", { code, name, device_key: true });
  paired(got.device_key ?? "");
}
/** Ядро впустило цей браузер: зберегти другу половину ключа й під'єднатись наново. */
export function paired(key: string): void {
  keepDeviceKey(key);
  core.web.paired = null;
  reopen?.();
}

/** Браузер: від'єднати цей пристрій. */
export async function logout(): Promise<void> {
  if (await call("/api/v1/web/logout", {}).then(() => true, () => false)) keepDeviceKey("");
  core.web.paired = false;
  core.online = false;
  core.state = null;
  reopen?.();
}

/** Вікно застосунку: стан доступу, адреси, чинний код, під'єднані пристрої. */
export async function webAccess(): Promise<WebAccessInfo> {
  return call<WebAccessInfo>("/api/v1/web");
}
export async function setWebAccess(body: { enabled?: boolean; port?: number; accept?: "sessions" | "settings" | "tls"; plain?: boolean; renew_tls?: boolean }): Promise<WebAccessInfo> {
  return call<WebAccessInfo>("/api/v1/web", body);
}
export async function webCode(level?: WebLevel): Promise<WebAccessInfo> {
  return call<WebAccessInfo>("/api/v1/web/code", level ? { level } : {});
}
export async function webSession(id: string, body: { revoke?: boolean; level?: WebLevel }): Promise<WebAccessInfo> {
  return call<WebAccessInfo>(`/api/v1/web/sessions/${id}`, body);
}

// ---- Сторонні сервери MCP ----

export async function mcpList(refresh = false): Promise<McpInfo> {
  return call<McpInfo>("/api/v1/mcp" + (refresh ? "?refresh=1" : ""));
}
export async function mcpAdd(body: Record<string, unknown>): Promise<McpInfo> {
  return call<McpInfo>("/api/v1/mcp", body);
}
export async function mcpAction(
  name: string, body: { remove?: boolean; login?: boolean; logout?: boolean; update?: Record<string, unknown> },
): Promise<McpInfo> {
  return call<McpInfo>("/api/v1/mcp/" + name.split("/").map(encodeURIComponent).join("/"), body);
}

// ---- Агенти: сесії в хості терміналів ----

export async function agents(): Promise<AgentsInfo> {
  return call<AgentsInfo>("/api/v1/agents");
}
export async function openAgent(body: {
  provider: string; title?: string; cwd?: string; command?: string; model?: string; effort?: string; mode?: string;
}): Promise<AgentsInfo> {
  return call<AgentsInfo>("/api/v1/agents", body);
}
export async function agentAction(
  id: string,
  body: { close?: boolean; reopen?: boolean; restart?: boolean; paused?: boolean;
          set?: { model?: string; effort?: string; mode?: string } },
): Promise<AgentsInfo> {
  return call<AgentsInfo>(`/api/v1/agents/${id}`, body);
}
/** Живий канал термінала. Завжди через ядро: у терміналі можна друкувати, тож канал іде з підписом власника,
 *  а вікно підписує лише для ядра — до хоста терміналів далі ходить саме ядро. Пристрій із мережі — під своїм сеансом. */
export async function agentSocket(id: string): Promise<WebSocket> {
  const path = `/api/v1/agents/${encodeURIComponent(id)}/io`;
  if (isWeb) return deviceSocket(path);
  boot = ""; // канал відкривають рідко, а ядро могло щойно перезапуститись: мітку питаємо наново
  const sign = await ownerSign("GET", path, undefined, AbortSignal.timeout(LINK_MS));
  return new WebSocket(base.replace(/^http/, "ws") + path + "?token=" + encodeURIComponent(token) + (sign ? "&sign=" + sign : ""));
}

/** Голос (AH-196): розпізнавання й відповідь веде сервер; ключі сервісів мови йдуть лише в один бік. */
export async function voiceInfo(): Promise<import("./types").VoiceInfo> {
  return call("/api/v1/voice");
}
export async function voiceSet(body: Record<string, unknown>): Promise<import("./types").VoiceInfo> {
  return call("/api/v1/voice", body);
}
/** Нове звернення: запис (WAV) або текст; `say` — лише озвучити (перевірка голосу). */
export async function voiceTurn(what: Blob | { text?: string; say?: string; speak?: boolean }, device: string): Promise<import("./types").VoiceTurn> {
  if (!(what instanceof Blob)) return call("/api/v1/voice/turn", { ...what, device });
  const r = await send("/api/v1/voice/turn?device=" + encodeURIComponent(device), { body: what, type: "audio/wav", signal: AbortSignal.timeout(30000) });
  if (!r.ok) {
    const data = await r.json().catch(() => ({}));
    throw new ApiError(r.status, refusal(r, data), data.code ?? "", data);
  }
  return r.json();
}
/** Чекає, доки стан звернення зміниться з `state` (сервер тримає запит до 25 с). */
export async function voiceWait(id: string, state: string): Promise<import("./types").VoiceTurn> {
  return call(`/api/v1/voice/turn/${encodeURIComponent(id)}?state=${encodeURIComponent(state)}&wait=25`, undefined, 40000);
}
export async function voiceAudio(id: string): Promise<{ data: ArrayBuffer; type: string }> {
  const r = await send(`/api/v1/voice/turn/${encodeURIComponent(id)}/audio`, { signal: AbortSignal.timeout(30000) });
  if (!r.ok) throw new ApiError(r.status, "");
  return { data: await r.arrayBuffer(), type: r.headers.get("Content-Type") ?? "audio/mpeg" };
}
