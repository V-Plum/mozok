// Сповіщення на цей пристрій через службу його браузера (AH-210). Лише для браузера: вікно Mozok сповіщає саме.
import { call, core, isWeb } from "./core.svelte";
import { inShell } from "./shell.svelte";

interface PushView { key: string; on: boolean; what: "all" | "asks"; alerts: boolean }
/** plain — сторінка без шифрування; install — iPhone дає сповіщення лише застосункові з екрана «Додому»;
 *  none — браузер не вміє; denied — власник пристрою заборонив; cert — браузер не довіряє сертифікату;
 *  old — ядро ще без сповіщень. */
type Why = "" | "plain" | "install" | "none" | "denied" | "cert" | "old";

const KEY = "cc.push";
export const push = $state({ ready: false, on: false, busy: false, why: "" as Why, what: "all" as "all" | "asks", alerts: true });

const standalone = () => matchMedia("(display-mode: standalone)").matches || (navigator as { standalone?: boolean }).standalone === true;
const apple = () => /iPhone|iPad/.test(navigator.userAgent) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);

function blocker(): Why {
  if (!isSecureContext) return "plain";
  if (apple() && !standalone()) return "install";
  if (!("serviceWorker" in navigator) || !("PushManager" in window) || typeof Notification === "undefined") return "none";
  return Notification.permission === "denied" ? "denied" : "";
}

type Choice = { what: "all" | "asks"; alerts: boolean };
/** Вибір пам'ятає й пристрій: після нового під'єднання все лишається, як він хотів. null — вимкнено. */
function remember(c: Choice | null) {
  try { c ? localStorage.setItem(KEY, JSON.stringify(c)) : localStorage.removeItem(KEY); } catch {}
}
function remembered(): Choice | null {
  try {
    const c = JSON.parse(localStorage.getItem(KEY) ?? "null");
    return c && typeof c === "object" ? { what: c.what === "asks" ? "asks" : "all", alerts: c.alerts !== false } : null;
  } catch { return null; }
}

const bytes = (s: string) => Uint8Array.from(atob(s.replace(/-/g, "+").replace(/_/g, "/")), (c) => c.charCodeAt(0));
const same = (a: ArrayBuffer | null | undefined, b: Uint8Array) => {
  const x = a ? new Uint8Array(a) : null;
  return !!x && x.length === b.length && x.every((v, i) => v === b[i]);
};

/** Підписка браузера на ключ саме цього ядра: стару, на інший ключ, замінює. */
async function subscribe(key: string): Promise<PushSubscriptionJSON> {
  await navigator.serviceWorker.register("/sw.js");
  const reg = await navigator.serviceWorker.ready;
  const want = bytes(key);
  let sub = await reg.pushManager.getSubscription();
  if (sub && !same(sub.options.applicationServerKey, want)) {
    await sub.unsubscribe();
    sub = null;
  }
  sub ??= await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: want });
  return sub.toJSON();
}

function take(v: PushView) {
  push.on = v.on;
  push.what = v.what;
  push.alerts = v.alerts;
}

/** Так браузер каже про сертифікат, якому не довіряє: сторінку відкрити дав, а службовий скрипт — ні. */
const untrusted = (e: unknown) => e instanceof DOMException && e.name === "SecurityError";

const API = "/api/v1/web/push";
let synced = false;
/** Раз на відкриття сторінки: стан від ядра. Якщо сповіщення тут увімкнено, підписку надсилаємо знову —
 *  браузер міг її змінити, а ядро — втратити. */
export async function pushSync(): Promise<void> {
  if (!core.web.paired) {      // від'єднали: наступне під'єднання — вже інший сеанс
    synced = push.ready = push.on = false;
    return;
  }
  if (!core.online) {      // з новим з'єднанням ключ пристрою міг змінитись, а з ним і підписка: звіримо знову
    synced = false;
    return;
  }
  if (!isWeb || inShell || synced) return;
  synced = true;
  push.why = blocker();
  try {
    const v = await call<PushView>(API);
    take(v);
    const want: Choice | null = v.on ? { what: v.what, alerts: v.alerts } : remembered();
    if (push.why || !want || Notification.permission !== "granted") push.on = false;      // без дозволу ядро думає, що сповіщає, а телефон мовчить
    else {
      try {
        take(await call<PushView>(API, { sub: await subscribe(v.key), ...want }));
        remember(want);
      } catch (e) {      // служба браузера зараз не відповіла: лишається те, що знає ядро
        if (untrusted(e)) { push.why = "cert"; push.on = false; }
      }
    }
  } catch (e) {
    if ((e as { status?: number }).status === 404) push.why = "old";
    else synced = false;
  }
  push.ready = synced;
}

/** Увімкнути. Кликати просто з натискання кнопки: інакше браузер не спитає дозволу. */
export async function pushOn(): Promise<void> {
  push.busy = true;
  try {
    const p = await Notification.requestPermission();
    if (p !== "granted") {
      push.why = p === "denied" ? "denied" : "";
      return;
    }
    push.why = "";
    const v = await call<PushView>(API);
    let sub: PushSubscriptionJSON;
    try {
      sub = await subscribe(v.key);
    } catch (e) {
      if (untrusted(e)) {
        push.why = "cert";
        return;
      }
      throw e;
    }
    take(await call<PushView>(API, { sub, what: push.what, alerts: push.alerts }));
    remember({ what: push.what, alerts: push.alerts });
    await call(API, { test: true });
  } finally {
    push.busy = false;
  }
}

export async function pushSet(what: "all" | "asks", alerts: boolean): Promise<void> {
  const v = await call<PushView>(API);
  take(await call<PushView>(API, { sub: await subscribe(v.key), what, alerts }));
  remember({ what, alerts });
}

export const pushTest = () => call(API, { test: true });

/** Вимкнути: спершу ядро, потім браузер. Перед від'єднанням пристрою — теж. */
export async function pushOff(): Promise<void> {
  push.busy = true;
  try {
    remember(null);
    take(await call<PushView>(API, { off: true }));
    const reg = await navigator.serviceWorker?.getRegistration();
    await (await reg?.pushManager?.getSubscription())?.unsubscribe();
  } finally {
    push.busy = false;
  }
}

/** Сторінка перед очима — показані сповіщення вже не потрібні; натиснуте веде на свою сторінку. Повертає «прибрати за собою». */
export function pushListen(go: (page: string) => void): () => void {
  if (!isWeb || inShell || !isSecureContext || !("serviceWorker" in navigator)) return () => {};
  const clear = async () => {
    if (document.visibilityState !== "visible") return;
    const reg = await navigator.serviceWorker.getRegistration().catch(() => undefined);
    for (const n of (await reg?.getNotifications?.()) ?? []) n.close();
  };
  const onMsg = (e: MessageEvent) => { if (e.data?.mozok === "go") go(String(e.data.page)); };
  navigator.serviceWorker.addEventListener("message", onMsg);
  document.addEventListener("visibilitychange", clear);
  clear();
  return () => {
    navigator.serviceWorker.removeEventListener("message", onMsg);
    document.removeEventListener("visibilitychange", clear);
  };
}
