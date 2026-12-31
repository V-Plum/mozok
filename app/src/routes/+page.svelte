<script lang="ts">
  import { onMount, untrack } from "svelte";
  import { fade, fly, slide } from "svelte/transition";
  import { chatAbout, chatNew, chatPost, connect, core, home, isWeb, journal, relang, runAction, saveTelegram, setCheck, setMute, setupDo, telegram, ui, why } from "$lib/core.svelte";
  import { lang, locale, t } from "$lib/i18n.svelte";
  import { inShell, isClient, openSetup } from "$lib/shell.svelte";
  import { actionName } from "$lib/journalNames";
  import { ACCENTS, applyPrefs, prefs } from "$lib/prefs.svelte";
  import Quit from "$lib/ui/Quit.svelte";
  import { activity, errandsGet, errandsPost, setHold } from "$lib/core.svelte";
  import { checkUpdate, initUpdates, installUpdate, retrySkipped, rollbackNow, upd } from "$lib/update.svelte";
  import { questionsOf } from "$lib/types";
  import type { ActionDef, Features, Health, JournalEntry, TelegramInfo } from "$lib/types";
  import Button from "$lib/ui/Button.svelte";
  import Dialog from "$lib/ui/Dialog.svelte";
  import Dot from "$lib/ui/Dot.svelte";
  import Mark from "$lib/ui/Mark.svelte";
  import Icon from "$lib/ui/Icon.svelte";
  import { markStatus } from "$lib/markState";
  import Seg from "$lib/ui/Seg.svelte";
  import Sheet from "$lib/ui/Sheet.svelte";
  import Palette from "$lib/ui/Palette.svelte";
  import { phone } from "$lib/phone.svelte";
  import Agents from "$lib/pages/Agents.svelte";
  import AgentLinks from "$lib/pages/AgentLinks.svelte";
  import AgentRules from "$lib/pages/AgentRules.svelte";
  import AdaptCard from "$lib/pages/Adapt.svelte";
  import TgApprove from "$lib/pages/TgApprove.svelte";
  import Skills from "$lib/pages/Skills.svelte";
  import Approvals from "$lib/pages/Approvals.svelte";
  import Backups from "$lib/pages/Backups.svelte";
  import Jobs from "$lib/pages/Jobs.svelte";
  import HomeLink from "$lib/pages/HomeLink.svelte";
  import Protect from "$lib/pages/Protect.svelte";
  import RouterLink from "$lib/pages/RouterLink.svelte";
  import VoiceCard from "$lib/pages/VoiceCard.svelte";
  import { initVoice, stopAudio, voice } from "$lib/voice.svelte";
  import Network from "$lib/pages/Network.svelte";
  import Plugins from "$lib/pages/Plugins.svelte";
  import Profile from "$lib/pages/Profile.svelte";
  import NetAccess from "$lib/pages/NetAccess.svelte";
  import PushCard from "$lib/pages/PushCard.svelte";
  import { push, pushListen, pushSync } from "$lib/push.svelte";
  import Pair from "$lib/pages/Pair.svelte";
  import Updates from "$lib/pages/Updates.svelte";
  import Data from "$lib/pages/Data.svelte";
  import Ring from "$lib/ui/charts/Ring.svelte";
  import Stack from "$lib/ui/charts/Stack.svelte";
  import Chats from "$lib/pages/Chats.svelte";
  import Errands from "$lib/pages/Errands.svelte";
  import Memory from "$lib/pages/Memory.svelte";
  import HaChangesCard from "$lib/ui/HaChangesCard.svelte";
  import DevicesCard from "$lib/ui/DevicesCard.svelte";
  import AgentLog from "$lib/pages/AgentLog.svelte";
  import Tour, { tourSeen } from "$lib/pages/Tour.svelte";
  import Inbox from "$lib/pages/Inbox.svelte";
  import Setup from "$lib/pages/Setup.svelte";
  import Pulse from "$lib/pages/Pulse.svelte";
  import Incidents from "$lib/pages/Incidents.svelte";

  const PAGES = [
    // Назви — функції: переклад береться під час показу, а не під час завантаження модуля.
    { id: "setup", title: () => t("Майстер") },
    { id: "overview", title: () => t("Огляд") },
    { id: "inbox", title: () => t("Вхідні") },
    { id: "agents", title: () => t("Агенти") },
    { id: "jobs", title: () => t("Завдання") },
    { id: "backups", title: () => t("Бекапи") },
    { id: "updates", title: () => t("Оновлення") },
    { id: "data", title: () => t("Дані") },
    { id: "network", title: () => t("Мережа") },
    { id: "journal", title: () => t("Журнал") },
    { id: "settings", title: () => t("Налаштування") },
  ] as const;
  type PageId = (typeof PAGES)[number]["id"];
  // Розділ, якому в цьому домі нічого показати, у меню не з'являється (AH-159).
  const NEEDS: Partial<Record<PageId, (f: Features) => boolean>> = {
    setup: (f) => !!f.setup, jobs: (f) => f.jobs, backups: (f) => f.backups, data: (f) => f.model || f.collector, network: (f) => !!f.network,
  };
  // Пристрій із мережі без повного рівня розмов і терміналів агентів не бачить зовсім (AH-257).
  const pages = $derived(PAGES.filter((p) => (!core.features ? p.id !== "setup" : (NEEDS[p.id]?.(core.features) ?? true)) && (p.id !== "agents" || ((!isWeb || core.web.level === "full") && core.features?.agents !== false))));

  let page = $state<PageId>("overview");
  // Розділ зник із меню (власник звузив рівень цього пристрою): на ньому не лишаємось, і вже завантажене зникає з екрана.
  $effect(() => {
    if (!core.features && page === "setup") return;      // чи є майстер, стане відомо за мить: адреса, що веде на нього, не губиться
    if (!pages.some((p) => p.id === page)) page = "overview";
  });
  let open = $state<Record<string, boolean>>({});
  const autoOpen: Record<string, boolean> = {}; // картки, які розгорнула сама система через проблему
  let pending = $state<ActionDef | null>(null); // дія, що чекає підтвердження
  let toasts = $state<{ id: number; ok: boolean; text: string }[]>([]);
  let entries = $state<JournalEntry[]>([]);
  let muteMenu = $state(false);
  let advanced = $state(false);
  let onlyProblems = $state(false);
  let arrange = $state(false); // режим «Налаштувати картки»: порядок і видимість
  const isAlert = (g: { state: string }) => g.state === "warn" || g.state === "crit";
  // Свій порядок цього вікна головніший; доки його немає, діє спільний з адаптації (AH-197).
  const st = $derived(core.state);
  const ownCards = $derived(prefs.groupOrder.length > 0 || prefs.groupHidden.length > 0);
  const cardOrder = $derived(ownCards ? prefs.groupOrder : (st?.adapt?.order ?? []));
  const cardHidden = $derived(ownCards ? prefs.groupHidden : (st?.adapt?.hidden ?? []));
  // Сховане людиною повертається з проблемою; сховане агентом — щойно картка перестає бути зеленою.
  const tucked = (g: { id: string; state: string }) => cardHidden.includes(g.id) && (ownCards ? !isAlert(g) : g.state === "ok");
  const ordered = $derived.by(() => {
    const rank = (id: string) => { const i = cardOrder.indexOf(id); return i < 0 ? 1e6 : i; };
    return (st?.groups ?? []).map((g, i) => ({ g, i })).sort((a, b) => rank(a.g.id) - rank(b.g.id) || a.i - b.i).map((x) => x.g);
  });
  // Схована картка повертається сама, щойно в ній проблема: сховати можна вигляд, а не тривогу.
  const shown = $derived(ordered.filter((g) => arrange || !tucked(g) && (!onlyProblems || g.state !== "ok")));
  function moveGroup(id: string, by: number) {
    const ids = ordered.map((g) => g.id);
    const i = ids.indexOf(id), j = i + by;
    if (i < 0 || j < 0 || j >= ids.length) return;
    [ids[i], ids[j]] = [ids[j], ids[i]];
    own(ids, cardHidden);
  }
  function own(order: string[], hidden: string[]) {
    prefs.groupHidden = [...hidden];
    prefs.groupOrder = [...order];
  }
  function toggleGroup(id: string) {
    own(ordered.map((g) => g.id), cardHidden.includes(id) ? cardHidden.filter((x) => x !== id) : [...cardHidden, id]);
  }
  let tg = $state<TelegramInfo | null>(null);
  let tgToken = $state("");
  let tgChat = $state("");
  let tgBusy = $state(false);
  let autostart = $state<boolean | null>(null); // null — поза оболонкою або ще невідомо

  let slim = $state(localStorage.getItem("cc.slim") === "1"); // бічну панель згорнуто до значків
  $effect(() => localStorage.setItem("cc.slim", slim ? "1" : "0"));
  let dataTab = $state<"model" | "collector" | "store">("model");
  let agentView = $state<"chats" | "errands" | "memory" | "terminals">((["terminals", "errands", "memory"] as const).find((v) => v === localStorage.getItem("cc.agents")) ?? "chats");
  $effect(() => localStorage.setItem("cc.agents", agentView));
  $effect(() => { if (core.features?.demo && agentView === "terminals") agentView = "chats"; });   // у демо термінали порожні
  const jOk = $derived(entries.filter((e) => e.ok).length);
  const jWho = $derived.by(() => {
    const n = (f: (a: string) => boolean) => entries.filter((e) => f(e.actor)).length;
    const ui = n((a) => a === "ui"), web = n((a) => a.startsWith("web:")), mcp = n((a) => a.startsWith("mcp:") || a === "agent");
    return [
      { key: "ui", label: t("ви у вікні Mozok"), value: ui, color: "var(--viz-1)" },
      { key: "web", label: t("із браузера"), value: web, color: "var(--viz-2)" },
      { key: "mcp", label: t("агенти"), value: mcp, color: "var(--viz-3)" },
      { key: "sys", label: t("система"), value: entries.length - ui - web - mcp, color: "var(--unknown)" },
    ];
  });
  const overall = $derived<Health>(!core.online && core.problem ? "crit" : !core.seen ? "unknown" : !core.online ? "crit" : (st?.state ?? "unknown"));
  const noHome = $derived(core.features?.home === false); // Home Assistant ще не під'єднано
  const headline = $derived(
    !core.online && core.problem === "port" ? t("Порт ядра зайнятий іншою програмою")
      : !core.online && core.problem === "crash" ? t("Ядро не запускається")
      : !core.online && core.problem === "hung" ? t("Ядро зависло, перезапускаю")
      : !core.online && core.problem === "launch" ? t("Ядро нема чим запустити")
      : !core.seen ? t("Під'єднуюсь до ядра…")
      : !core.online ? (isWeb && core.web.host ? t("Сервер {name} не відповідає", { name: core.web.host }) : t("Ядро не відповідає"))
      : !st?.problems && noHome ? t("Під'єднайте Home Assistant")
      : st?.hold && !st.problems ? st.hold.title + "…"
      : !st || (st.state === "unknown" && st.core.uptime_sec < 180) ? t("Перевіряю дім…")
      : st.problems === 0 ? t("Усе гаразд")
      : st.problems === 1 ? t("Одна проблема") : t("Проблем: {n}", { n: st.problems }),
  );
  const subline = $derived(
    !core.online && core.problem === "port" ? t("Ядро не може зайняти {url}: там відповідає інша програма або адреса недоступна. Закрийте ту програму — Mozok запустить ядро сам. Доти вартовий, завдання й сповіщення не працюють.", { url: core.info.url })
      : !core.online && core.problem === "crash" ? t("Ядро кілька разів поспіль завершилось одразу після запуску; пробую далі, з паузами.") + (core.crash ? " " + t("Останнє повідомлення ядра: {text}", { text: core.crash }) : "") + " " + (core.rollback ? t("Це почалось після оновлення: можна повернути версію {v}, з якої оновлювались.", { v: core.rollback }) : t("Якщо це почалось після оновлення, встановіть попередню версію зі сторінки випусків."))
      : !core.online && core.problem === "hung" ? t("Процес ядра працював, але три хвилини не відповідав. Mozok завершив його й запускає знову.")
      : !core.online && core.problem === "launch" ? t("Не знайдено Python або файли ядра: встановлення неповне, або їх прибрав антивірус. Встановіть Mozok ще раз; пробую знову щопівхвилини.") + (core.rollback ? " " + t("Це сталося одразу після оновлення — можна повернути попередню версію кнопкою нижче.") : "")
      : !core.seen ? ""
      : !core.online && isWeb ? t("Можливо, комп'ютер вимкнено, він перезавантажується або з Mozok на ньому вийшли. Пробую знову кожні кілька секунд.")
      : !core.online ? t("Вартовий, завдання й сповіщення зараз не працюють. Пробую під'єднатись знову.")
      : st && st.problems > 0 ? t("Картки з проблемами розкрито нижче.")
      : st?.hold ? st.hold.detail
      : noHome ? t("Поки що Mozok стежить лише за цим комп'ютером і мережею.")
      : !st || (st.state === "unknown" && st.core.uptime_sec < 180) ? t("Перша перевірка триває до хвилини.")
      : t("Вартовий стежить за домом. Проблем не знайдено."),
  );
  const current = $derived(PAGES.find((p) => p.id === page)!);

  // Вхідна скринька (AH-209): скільки всього чекає на людину; запити агентів важливіші за новини.
  const inbox = $derived(st?.inbox ?? []);
  const needs = $derived(inbox.filter((i) => i.kind === "ask" || i.kind === "approval").length);
  const unread = $derived(inbox.filter((i) => i.kind === "done" || i.kind === "failed").length);
  // Бейдж розділу (AH-273): число подій, які варто побачити, і колір за найважчою з них. Рахує ядро; старіше ядро
  // бейджів не віддає — тоді лишається лічильник «Вхідних», як був.
  function badge(id: string): { n: number; level: "info" | "warn" | "crit"; title: string } | null {
    if (!core.online) return null;
    const all = st?.badges;
    const b = all ? all[id] : id === "inbox" && needs + unread ? { n: needs + unread, level: needs ? ("warn" as const) : ("info" as const) } : null;
    if (!b || !b.n) return null;
    const title =
      id === "inbox" && needs ? t("чекає на вас: {n}", { n: needs })
      : id === "inbox" ? t("непрочитаного: {n}", { n: b.n })
      : id === "updates" ? t("чекає оновлень чи перезапуску: {n}", { n: b.n })
      : b.level === "crit" ? t("варто побачити: {n}, серед них є проблема", { n: b.n })
      : b.level === "warn" ? t("варто побачити: {n}", { n: b.n })
      : t("нового: {n}", { n: b.n });
    return { ...b, title };
  }
  const marks = $derived(Object.fromEntries(pages.map((p) => [p.id, badge(p.id)])) as Record<string, ReturnType<typeof badge>>);
  // Телефон (AH-213): унизу — чотири головні розділи з підписами, решта — під «Ще».
  const MAIN: PageId[] = ["overview", "setup", "inbox", "agents", "updates", "backups", "jobs", "settings"];
  const mainPages = $derived(!phone.current || pages.length <= 5 ? pages : MAIN.map((id) => pages.find((p) => p.id === id)).filter((p) => !!p).slice(0, 4));
  const restPages = $derived(pages.filter((p) => !mainPages.includes(p)));
  let more = $state(false);
  $effect(() => { if (!phone.current) more = false; });
  const LEVELS = ["info", "warn", "crit"] as const;
  const restMark = $derived.by(() => {
    const all = restPages.map((p) => marks[p.id]).filter((m) => !!m);
    if (!all.length) return null;
    const n = all.reduce((sum, m) => sum + m.n, 0);
    return { n, level: LEVELS[Math.max(...all.map((m) => LEVELS.indexOf(m.level)))], title: t("варто побачити: {n}", { n }) };
  });
  // Запити, що чекають рішення: на телефоні — рядок під шапкою, а не картки поверх пів екрана. Запит відкритої розмови видно в ній самій.
  const waiting = $derived(inbox.filter((i) => i.kind === "approval" || (i.kind === "ask" && i.chat !== ui.chat)));
  // На «Розмовах» про запити інших розмов каже число біля назви: рядок лише забирав би місце.
  const waitBar = $derived(phone.current && waiting.length > 0 && page !== "inbox" && !(page === "agents" && agentView === "chats" && waiting.every((i) => i.kind === "ask")));
  function openChat(id: string) {
    if (!id) return;
    localStorage.setItem("cc.chat", id);
    ui.openChat = id;
    agentView = "chats";
    page = "agents";
  }
  // «Спитати агента про це» (AH-212): ядро відкриває розмову з довідкою про проблему, картку чи запис журналу.
  let asking = $state("");
  const canAsk = $derived((!isWeb || core.web.level === "full") && core.features?.agents !== false); // «Спитати агента» починає розмову: лише повний рівень (AH-257) і лише де є агент
  async function askAgent(kind: "alert" | "journal" | "incident", id: string) {
    if (asking) return;
    asking = kind + ":" + id;
    try {
      openChat((await chatAbout(kind, id)).opened);
    } catch (e) {
      toast(false, why(e, t("Ядро не відповіло.")));
    } finally {
      asking = "";
    }
  }
  let tour = $state(false);           // перші кроки після майстра (AH-214); повторити — у «Налаштуваннях»
  // Палітра команд (AH-211): Ctrl+K або пошук у меню.
  let palette = $state(false);
  let unsent = $state("");            // питання, яке не вдалося поставити: повертається в поле, а не губиться
  const agentPage = $derived(pages.some((p) => p.id === "agents"));
  const places = $derived([
    ...pages.map((p) => ({ id: p.id as string, page: p.id as string, title: p.title() })),
    ...(agentPage ? [{ id: "agents.chats", title: t("Розмови") }, { id: "agents.errands", title: t("Доручення") }, { id: "agents.memory", title: t("Пам'ять") }, ...(core.features?.demo ? [] : [{ id: "agents.terminals", title: t("Термінали") }])].map((x) => ({ ...x, page: "agents", under: t("Агенти") })) : []),
    ...(pages.some((p) => p.id === "data") ? [{ id: "data.model", title: t("Модель будинку") }, { id: "data.collector", title: t("Колектор") }, { id: "data.store", title: t("База") }].map((x) => ({ ...x, page: "data", under: t("Дані") })) : []),
  ]);
  function openPlace(id: string) {
    const [p, tab] = id.split(".");
    if (p === "agents" && tab) agentView = tab as typeof agentView;
    if (p === "data" && tab) dataTab = tab as typeof dataTab;
    page = p as PageId;
  }
  // Питання з палітри — звичайна нова розмова: та сама довідка про дім і ті самі запити дозволів.
  async function askNew(text: string) {
    let id = "";
    try {
      const title = text.replace(/\s+/g, " ").slice(0, 60);
      id = (await chatNew({ title, mode: "manual", snapshot: prefs.chatSnapshot })).opened ?? "";
      if (id) { ui.draft = { chat: id, text }; await chatPost(id, { send: text, after: 0 }); ui.draft = null; }
    } catch (e) {
      toast(false, why(e, t("Ядро не відповіло.")));
      if (!id) { unsent = text; palette = true; }
    }
    openChat(id);                                  // і після збою: розмова вже є, а невідправлене питання стоїть у полі
  }
  function hotkey(e: KeyboardEvent) {
    // На латинській розкладці вирішує літера, на решті — місце клавіші: на українській там «л». У терміналі Ctrl+K — команда самої оболонки.
    if (!(/^[a-z]$/i.test(e.key) ? e.key.toLowerCase() === "k" : e.code === "KeyK") || !(e.ctrlKey || e.metaKey) || e.shiftKey || e.altKey || e.repeat) return;
    if ((e.target as HTMLElement | null)?.closest?.(".xterm")) return;
    e.preventDefault();
    if (palette) palette = false;
    else openPalette();
  }
  function openPalette() {
    if (!pending && !quitting && !(isWeb && core.web.paired === false) && !document.querySelector('[aria-modal="true"]')) palette = true;
  }
  $effect(() => { if (pending || quitting) palette = false; });   // підтвердження з трея чи сповіщення не ховається під палітрою
  const toolName = (n: string | undefined) => (n ?? "").replace(/^mcp__([^_]+(?:_[^_]+)*?)__/, "$1 · ");
  async function osNotify(title: string, body: string) {
    try {
      if (inShell) await (await import("@tauri-apps/api/core")).invoke("notify", { title, body });
      else if (typeof Notification !== "undefined" && Notification.permission === "granted") new Notification(title, { body });
    } catch {}
  }
  // Нове у скриньці, коли вікно не перед очима, — системне сповіщення. Те, що вже було на момент відкриття, не новина.
  let known: Set<string> | null = null;
  $effect(() => {
    const list = st?.inbox;
    if (!list) return;
    const ids = new Set(list.map((i) => i.id));
    const fresh = known === null ? [] : list.filter((i) => !known!.has(i.id) && i.kind !== "alert");
    known = ids;
    if (push.on || prefs.osNotify === "off" || (document.hasFocus() && document.visibilityState === "visible")) return;
    for (const i of fresh) {
      if (i.kind === "approval") {
        const a = st?.approvals?.find((x) => x.id === i.approval);
        osNotify(t("{name} просить дозволу", { name: (a?.actor ?? "").replace(/^mcp:/, "") }), a ? `${a.title}: ${a.target}` : "");
      } else if (i.kind === "ask" && i.question) osNotify(t("Агент питає"), `${i.name}: ${questionsOf(i.input)[0]?.question ?? ""}`);
      else if (i.kind === "ask" && i.plan) osNotify(t("Агент подав план"), `${i.name}${i.body ? ": " + i.body.slice(0, 160) : ""}`);
      else if (i.kind === "ask") osNotify(t("Агент просить дозволу"), `${i.name}: ${toolName(i.tool)}`);
      else if (prefs.osNotify === "all")
        osNotify(i.kind === "failed" ? t("Хід агента завершився з помилкою") : t("Агент закінчив"), `${i.name}${i.body ? ": " + i.body.slice(0, 160) : ""}`);
    }
  });
  $effect(() => { void [core.online, core.web.paired]; untrack(pushSync); });      // підписку поновлює кожне відкриття сторінки
  let webNotify = $state(typeof Notification !== "undefined" && isSecureContext ? Notification.permission : "denied");
  $effect(() => {
    if (!inShell) document.title = (needs + unread ? `(${needs + unread}) ` : "") + "Mozok";
  });
  const muteText = $derived(
    !st?.mute.active ? t("Сповіщення увімкнено")
      : st.mute.until ? t("Без сповіщень до {t}", { t: clock(st.mute.until) }) : t("Без сповіщень"),
  );
  // На телефоні коротко: головне — чи тихо й доки.
  const muteShort = $derived(!st?.mute.active ? t("Увімкнено") : st.mute.until ? t("Тиша до {t}", { t: clock(st.mute.until) }) : t("Тиша"));

  function clock(ts: number): string {
    return new Date(ts * 1000).toLocaleTimeString(locale(), { hour: "2-digit", minute: "2-digit" });
  }
  function stamp(ts: number): string {
    const d = new Date(ts * 1000);
    const today = d.toDateString() === new Date().toDateString();
    return (today ? "" : d.toLocaleDateString(locale(), { day: "numeric", month: "short" }) + ", ") + clock(ts);
  }
  function uptime(sec: number): string {
    const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60);
    return h >= 24 ? t("{d} д {h} год", { d: Math.floor(h / 24), h: h % 24 })
      : h ? t("{h} год {m} хв", { h, m }) : t("{m} хв", { m });
  }
  // Що вміє це встановлення: перечитуємо з кожним новим з'єднанням (ядро могло перезапуститись із плагінами).
  $effect(() => {
    if (core.online) home().catch(() => {});
  });
  // Новий дім: перше, що видно, — майстер. Один раз за запуск, і лише якщо не просили іншої сторінки.
  let greeted = false;
  $effect(() => {
    if (greeted || !core.features) return;
    greeted = true;
    if (core.features.setup && !core.features.home && page === "overview" && !isWeb) page = "setup";
  });
  async function openWizard() {
    try {
      await setupDo("start");
      await home();
      page = "setup";
    } catch (e) {
      toast(false, why(e, t("Ядро не відповіло.")));
    }
  }
  function untilMorning(): number {
    const now = new Date(), at = new Date(now);
    at.setHours(8, 0, 0, 0);
    if (at <= now) at.setDate(at.getDate() + 1);
    return Math.ceil((at.getTime() - now.getTime()) / 60000);
  }

  // Смужка голосу: видно, поки триває звернення, і ще трохи після відповіді.
  let voiceTick = $state(0);
  const voiceShown = $derived(voice.at > 0 && (voice.phase !== "idle" || voiceTick < voice.at + (voice.error ? 9000 : 6000)));
  $effect(() => {
    voiceTick = voice.at;
    if (voice.phase !== "idle") return;
    const timer = setTimeout(() => (voiceTick = Date.now()), voice.error ? 9100 : 6100);
    return () => clearTimeout(timer);
  });
  // «Безпека» (AH-295): чи діє дозвіл, даний у розмові доручення, в усіх його запусках. null — ядро старіше або доступу немає.
  let errandPolicy = $state<"errand" | "run" | null>(null);
  let policyBusy = $state(false);
  async function setErrandPolicy(v: "errand" | "run") {
    if (v === errandPolicy) return;
    policyBusy = true;
    try {
      errandPolicy = (await errandsPost({ policy: v })).allow_policy ?? v;
    } catch (e) {
      toast(false, why(e, t("Ядро не відповіло.")));
    } finally {
      policyBusy = false;
    }
  }
  let rollAsk = $state(false);
  async function rollBack() {
    const err = await rollbackNow();
    if (err) toast(false, t("Не вдалося повернути попередню версію: {why}", { why: ({ no_release: t("її випуску не знайдено"), no_network: t("немає зв'язку з сервером оновлень"), no_download: t("інсталятор не завантажився"),
      no_install: t("інсталятор не запустився"), state_write: t("не вдалося записати стан на диск"), no_rollback: t("повертатись уже нема до чого") } as Record<string, string>)[err] ?? t("невідома помилка") }));
    rollAsk = false;
  }
  function toast(ok: boolean, text: string) {
    const id = Date.now() + Math.random();
    toasts.push({ id, ok, text });
    if (ok) setTimeout(() => (toasts = toasts.filter((x) => x.id !== id)), 5000);
  }
  async function execute(a: ActionDef) {
    pending = null;
    const r = await runAction(a.id, a.risk !== "safe", undefined, a.risk === "dangerous" ? a.target : undefined);
    toast(r.ok, r.result);
    if (page === "journal") entries = await journal();
  }
  function request(id: string) {
    const a = core.actions[id];
    if (!a || core.running[id]) return;
    if (a.risk === "safe") execute(a);
    else pending = a;
  }
  async function mute(minutes: number | null) {
    muteMenu = false;
    try {
      await setMute(minutes);
    } catch (e) {
      toast(false, why(e, t("Не вдалося змінити Mute: ядро не відповіло.")));
    }
  }
  // Пауза всієї системи з трея (AH-177): завдання не стартують, сповіщення мовчать; сама закінчується.
  let quitting = $state(false);
  let holdUntil = $state<number | null>(null);
  const held = $derived(holdUntil !== null && holdUntil * 1000 > Date.now());
  async function hold(minutes: number) {
    try {
      holdUntil = (await setHold(minutes)).hold_until;
      toast(true, minutes ? t("Mozok на паузі на годину: завдання не стартують, сповіщення мовчать.") : t("Паузу знято."));
    } catch (e) {
      toast(false, why(e, t("Не вдалося змінити паузу: ядро не відповіло.")));
    }
  }
  $effect(() => {
    if (!core.online) return;
    const look = () => activity().then((a) => (holdUntil = a.hold_until)).catch(() => {});
    look();
    const timer = setInterval(look, 30000);
    return () => clearInterval(timer);
  });
  $effect(() => {
    const args = { held, hold: t("Призупинити на годину"), unhold: t("Зняти паузу") };
    if (inShell)
      import("@tauri-apps/api/core").then(({ invoke }) => invoke("set_hold", args)).catch(() => {});
  });
  async function pauseCheck(id: string, enabled: boolean) {
    try {
      await setCheck(id, enabled);
      toast(true, enabled ? t("Перевірку ввімкнено.") : t("Перевірку поставлено на паузу. Вартовий її пропускатиме."));
    } catch (e) {
      toast(false, why(e, t("Не вдалося змінити перевірку: ядро не відповіло.")));
    }
  }
  let sub = $state(""); // вкладка всередині сторінки: `--page data.collector`
  function go(p: string | null | undefined, action?: string | null) {
    const [id, tab = ""] = (p ?? "").split(".");
    if (id && PAGES.some((x) => x.id === id)) {
      page = id as PageId;
      sub = tab;
    }
    if (action && core.actions[action]) request(action);
  }

  // Картки з проблемами розкриваються самі; закриту вручну не чіпаємо.
  $effect(() => {
    // Картка розгортається сама лише на справжню проблему (не на «ще не перевірено» після запуску ядра)
    // і сама ж згортається, коли проблема минула; те, що розгорнув чи згорнув власник, лишається як є.
    for (const g of st?.groups ?? []) {
      const alert = g.state === "warn" || g.state === "crit";
      if (alert && open[g.id] === undefined) { open[g.id] = true; autoOpen[g.id] = true; }
      else if (!alert && autoOpen[g.id]) { delete open[g.id]; delete autoOpen[g.id]; }
    }
  });
  $effect(() => {
    void [prefs.theme, prefs.hue, prefs.glass, prefs.compact, prefs.anim, prefs.closeToTray, prefs.startHidden, prefs.autoUpdate, prefs.lang, prefs.groupOrder, prefs.groupHidden];
    applyPrefs();
  });
  $effect(() => {
    void lang(); // журнал і налаштування Telegram приходять від ядра вибраною мовою
    if (page === "journal" && core.online) journal().then((e) => (entries = e)).catch(() => {});
  });

  // Зміна мови: ядро має відповідати новою мовою, меню трея — показати нові підписи.
  let langSeen: string | null = null;
  $effect(() => {
    const now = lang();
    if (langSeen !== null && langSeen !== now) relang();
    langSeen = now;
  });
  $effect(() => {
    const labels = {
      open: t("Відкрити"),
      mute: t("Без сповіщень на годину"),
      unmute: t("Увімкнути сповіщення"),
      quit: t("Вийти"),
    };

    if (inShell)
      import("@tauri-apps/api/core").then(({ invoke }) => invoke("set_tray_labels", labels)).catch(() => {});
  });

  // Знак у треї (AH-275): жовтий чи червоний за найгіршим станом, сірий — ядро мовчить. Міняється не частіше ніж раз на 4 с,
  // тож коротке мигання стану його не смикає; «невідомо» після старту — звичайний знак.
  const trayWant = $derived(!core.online ? (core.seen || core.problem ? "off" : null) : overall === "warn" || overall === "crit" ? overall : "");
  let trayMark = $state<string | null>(null);      // null — ще не знаємо: оболонка лишає той значок, що є (сторінку могли перезавантажити посеред проблеми)
  let trayAt = 0;
  $effect(() => {
    const want = trayWant;
    if (want === null || want === untrack(() => trayMark)) return;
    const timer = setTimeout(() => { trayMark = want; trayAt = Date.now(); }, Math.max(1000, trayAt + 4000 - Date.now()));
    return () => clearTimeout(timer);
  });
  // Трей показує те саме, що й верх вікна: стан і Mute.
  $effect(() => {
    const tooltip = `Mozok${isClient && core.web.host ? ` (${core.web.host})` : ""}: ${headline}${needs ? " · " + t("чекає на вас: {n}", { n: needs }) : ""}${st?.mute.active ? " · " + t("без сповіщень") : ""}`;
    const muted = !!st?.mute.active, mark = trayMark;
    if (inShell)
      import("@tauri-apps/api/core").then(({ invoke }) => invoke("set_tray", { tooltip, muted, mark })).catch(() => {});
  });
  async function setAutostart(on: boolean) {
    try {
      const a = await import("@tauri-apps/plugin-autostart");
      await (on ? a.enable() : a.disable());
      autostart = await a.isEnabled();
    } catch {
      toast(false, t("Не вдалося змінити автозапуск."));
    }
  }

  $effect(() => {
    void lang();
    if (page === "settings" && core.online && !isWeb) telegram().then((info) => (tg = info)).catch(() => {});
    if (page === "settings" && core.online) errandsGet().then((e) => (errandPolicy = e.allow_policy ?? null)).catch(() => {});
  });
  async function tgSave(body: Parameters<typeof saveTelegram>[0], done: string) {
    tgBusy = true;
    try {
      tg = await saveTelegram(body);
      tgToken = "";
      tgChat = "";
      toast(true, done);
    } catch (e) {
      toast(false, e instanceof Error ? e.message : t("Не вдалося зберегти."));
    } finally {
      tgBusy = false;
    }
  }

  onMount(() => {
    const stop = connect();
    const stopUpdates = initUpdates();
    const stopPush = pushListen((p) => go(p));
    let unlisten = () => {};
    (async () => {
      if (!inShell) {
        go(new URLSearchParams(location.search).get("page")); // у браузері: ?page=data.store
        return;
      }
      const { invoke } = await import("@tauri-apps/api/core");
      const { listen } = await import("@tauri-apps/api/event");
      const { getCurrentWindow } = await import("@tauri-apps/api/window");
      type Intent = { page?: string | null; action?: string | null; hidden?: boolean };
      const intent = await invoke<Intent>("launch_intent");
      go(intent.page);
      unlisten = await listen<Intent>("intent", (e) => go(e.payload.page, e.payload.action));
      await applyPrefs();
      // «Запускати згорнутим» — лише для звичайного запуску; коли просять конкретну сторінку чи дію, вікно потрібне.
      const quiet = intent.hidden || (prefs.startHidden && !intent.page && !intent.action);
      if (!quiet) await getCurrentWindow().show();
      const unTray = await listen<string>("tray", (e) => {
        if (e.payload === "quit") quitting = true;
        else if (e.payload === "hold60") hold(60);
        else if (e.payload === "unhold") hold(0);
        else mute(e.payload === "mute60" ? 60 : null);
      });
      // Наглядач в оболонці перезавантажує сторінку, якщо вона замовкла (вікно впало чи зависло).
      invoke("ui_alive").catch(() => {});
      const beat = setInterval(() => invoke("ui_alive").catch(() => {}), 20000);
      const unVoice = await initVoice();
      const unIntent = unlisten;
      unlisten = () => { unIntent(); unTray(); unVoice(); clearInterval(beat); };
      import("@tauri-apps/plugin-autostart").then((a) => a.isEnabled()).then((v) => (autostart = v)).catch(() => {});
      // Дію з командного рядка відкриваємо, коли вже відомий перелік дій.
      if (intent.action) {
        const wait = setInterval(() => {
          if (core.actions[intent.action!]) { clearInterval(wait); go(null, intent.action); }
        }, 200);
        setTimeout(() => clearInterval(wait), 10000);
      }
    })();
    return () => { stop(); stopUpdates(); stopPush(); unlisten(); };
  });
</script>

<svelte:window onkeydown={hotkey} />

{#if isWeb && core.web.paired === false}
  <Pair />
{:else}
<div class={["shell", { slim }]}>
  <nav class="glass-2">
    <div class="brand">
      <Dot state={overall} />
      <span>Mozok</span>
      <button class="fold" onclick={() => (slim = !slim)} title={slim ? t("Розгорнути панель") : t("Згорнути панель")} aria-label={slim ? t("Розгорнути панель") : t("Згорнути панель")} aria-expanded={!slim}>
        <span class={["chev", { back: !slim }]}><Icon name="chevron" size={16} /></span>
      </button>
    </div>
    {#if !phone.current}
      <button class="nav find" onclick={openPalette} title={t("Знайти розділ, дію чи розмову (Ctrl+K)")} aria-haspopup="dialog" aria-keyshortcuts="Control+K">
        <Icon name="search" /><span>{t("Знайти")}</span><kbd>Ctrl K</kbd>
      </button>
    {/if}
    {#each mainPages as p (p.id)}
      <button class={["nav", { active: page === p.id }]} aria-current={page === p.id ? "page" : undefined} onclick={() => (page = p.id)} title={p.title()} aria-label={marks[p.id] ? `${p.title()}: ${marks[p.id]!.title}` : undefined}>
        <Icon name={p.id} />
        <span>{p.title()}</span>
        {#if marks[p.id]}<i class={["count", "num", marks[p.id]!.level]} title={marks[p.id]!.title} aria-hidden="true">{marks[p.id]!.n > 99 ? "99+" : marks[p.id]!.n}</i>{/if}
      </button>
    {/each}
    {#if restPages.length}
      <button class={["nav", { active: restPages.some((p) => p.id === page) }]} aria-current={restPages.some((p) => p.id === page) ? "true" : undefined} onclick={() => (more = true)} aria-haspopup="dialog" aria-expanded={more} aria-label={restMark ? `${t("Ще")}: ${restMark.title}` : undefined}>
        <Icon name="more" />
        <span>{t("Ще")}</span>
        {#if restMark}<i class={["count", "num", restMark.level]} title={restMark.title} aria-hidden="true">{restMark.n > 99 ? "99+" : restMark.n}</i>{/if}
      </button>
    {/if}
    <div class="grow"></div>
  </nav>

  <main>
    <header class="bar">
      <h1>{current.title()}</h1>
      {#if page === "agents"}
        <Seg bind:value={agentView} label={t("Агенти")} options={[["chats", t("Розмови")], ["errands", t("Доручення")], ["memory", t("Пам'ять")], ...(core.features?.demo ? [] : [["terminals", core.features?.helper ? t("Термінали й {name}", { name: core.features.helper }) : t("Термінали")] as [typeof agentView, string]])]} />
      {:else if page === "data"}
        <Seg bind:value={dataTab} label={t("Дані")} options={[["model", t("Модель будинку")], ["collector", t("Колектор")], ["store", t("База")]]} />
      {/if}
      <div class="grow"></div>
      {#if upd.status === "available" || upd.status === "installing"}
        <button class="pill new" title={t("Є версія {v}", { v: upd.next })} onclick={() => (page = "settings")} transition:fade={{ duration: 140 }}>
          <Icon name="updates" size={16} />
          <span class="num">{upd.status === "installing" ? t("Оновлююсь…") : phone.current ? upd.next : t("Є версія {v}", { v: upd.next })}</span>
        </button>
      {/if}
      {#if st}
        <div class="mute">
          <button class={["pill", { on: st.mute.active }]} aria-expanded={muteMenu} aria-label={muteText} title={muteText}
                  onclick={() => (muteMenu = !muteMenu)}>
            <Icon name={st.mute.active ? "belloff" : "bell"} size={16} />
            <span class="num">{phone.current ? muteShort : muteText}</span>
          </button>
          {#if muteMenu}
            <div class="menu glass-3" transition:fly={{ y: -4, duration: 140 }}>
              {#if st.mute.active}
                <button onclick={() => mute(null)}>{t("Увімкнути сповіщення")}</button>
              {/if}
              <button onclick={() => mute(60)}>{t("Без сповіщень на годину")}</button>
              <button onclick={() => mute(untilMorning())}>{t("До 08:00")}</button>
              <button onclick={() => mute(0)}>{t("Поки не ввімкну")}</button>
              <p class="muted">{t("«Home Assistant не відповідає» прийде й під час тиші.")}</p>
            </div>
          {/if}
        </div>
      {/if}
    </header>
    {#if waitBar}
      <button class="waits" onclick={() => { const one = waiting.length === 1 && waiting[0].kind === "ask" ? waiting[0].chat : ""; if (one) openChat(one); else page = "inbox"; }}>
        <Dot state="warn" size="s" />
        <span>{waiting.length === 1 && waiting[0].name ? `${waiting[0].name}: ${waiting[0].question ? t("агент питає") : waiting[0].plan ? t("агент подав план") : t("агент просить дозволу")}` : t("Чекає на ваше рішення: {n}", { n: waiting.length })}</span>
        <b>{t("Переглянути")}</b>
      </button>
    {/if}

    {#key page}
      <section class={{ fill: page === "setup" || (page === "agents" && agentView === "chats") }}>
        {#if page === "setup"}
          <Setup {toast} onclose={() => { page = "overview"; home().catch(() => {}); if (!tourSeen()) tour = true; }} />
        {:else if page === "overview"}
          <div class={["hero", "glass-2", "rise", overall]}>
            <Mark status={markStatus(st?.groups, core.online, core.seen || !!core.problem)} />
            <div>
              <h2 class="headline">{headline}</h2>
              <p class="muted">{subline}</p>
            </div>
            <div class="grow"></div>
            {#if !core.online && core.rollback}
              {#if rollAsk}
                <span class="muted rollask">{t("Mozok завантажить версію {v} з її випуску, перевірить підпис, встановить і перезапуститься. Дані, які нова версія вже змінила, лишаться як є.", { v: core.rollback })}</span>
                <Button onclick={() => (rollAsk = false)} disabled={upd.rolling}>{t("Скасувати")}</Button>
                <Button kind="accent" busy={upd.rolling} onclick={rollBack}>{t("Так, повернути")}</Button>
              {:else}
                <Button kind="accent" onclick={() => (rollAsk = true)}>{t("Повернути версію {v}", { v: core.rollback })}</Button>
              {/if}
            {/if}
            {#if noHome && core.online}<Button kind="accent" onclick={() => (page = core.features?.setup ? "setup" : "settings")}>{t("Під'єднати")}</Button>{/if}
            {#if core.actions["watchdog.run_now"] && core.online}
              <Button busy={core.running["watchdog.run_now"]} onclick={() => request("watchdog.run_now")}>
                {t("Перевірити зараз")}
              </Button>
            {/if}
          </div>

          <Pulse uptime={st ? uptime(st.core.uptime_sec) : ""} />
          <Incidents current={st?.incident?.id ?? null} {canAsk} {asking} onask={(id) => askAgent("incident", id)} />

          <div class="filters rise" style:--i={1}>
            <button class={["chip", { on: !onlyProblems }]} onclick={() => (onlyProblems = false)}>{t("Усе")}</button>
            <button class={["chip", { on: onlyProblems }]} onclick={() => (onlyProblems = true)}>
              {t("Лише проблеми")}{st?.problems ? ` · ${st.problems}` : ""}
            </button>
            <span class="grow"></span>
            {#if arrange && ownCards}
              <button class="chip" onclick={() => { prefs.groupOrder = []; prefs.groupHidden = []; }}>{t("Скинути")}</button>
            {/if}
            <button class={["chip", { on: arrange }]} onclick={() => (arrange = !arrange)}>{arrange ? t("Готово") : t("Налаштувати картки")}</button>
          </div>
          {#if !arrange && !ownCards && !onlyProblems && ordered.some(tucked)}
            <p class="muted">{t("Сховано карток: {n}. Показати їх можна в «Налаштувати картки».", { n: ordered.filter(tucked).length })}</p>
          {/if}
          {#if !arrange && onlyProblems && st && !st.groups.some((g) => g.state !== "ok")}
            <p class="muted empty">{t("Проблем немає.")}</p>
          {/if}
          <div class="grid">
            {#each shown as g, i (g.id)}
              <article class={["card", "glass-2", "rise", { off: arrange && cardHidden.includes(g.id) }]} style:--i={i + 1}>
                {#if arrange}
                  <div class="card-head arr">
                    <Dot state={g.state} />
                    <h3>{g.title}</h3>
                    {#if cardHidden.includes(g.id)}<span class="muted hid">{t("сховано")}</span>{/if}
                    <button class="arr-btn" disabled={i === 0} aria-label={t("Вище")} title={t("Вище")} onclick={() => moveGroup(g.id, -1)}>↑</button>
                    <button class="arr-btn" disabled={i === shown.length - 1} aria-label={t("Нижче")} title={t("Нижче")} onclick={() => moveGroup(g.id, 1)}>↓</button>
                    <button class="arr-btn wide" onclick={() => toggleGroup(g.id)}>{cardHidden.includes(g.id) ? t("Показати") : t("Сховати")}</button>
                  </div>
                {:else}
                <button class="card-head" aria-expanded={!!open[g.id]} onclick={() => { open[g.id] = !open[g.id]; delete autoOpen[g.id]; }}>
                  <Dot state={g.state} />
                  <h3>{g.title}</h3>
                  <span class="segs" aria-hidden="true">
                    {#each g.items.slice(0, 14) as it (it.id)}<i class={it.paused ? "unknown" : it.state}></i>{/each}
                  </span>
                  {#each g.metrics as m (m.label)}
                    <span class="metric num">{m.value} <small>{m.label}</small></span>
                  {/each}
                  <span class={["chev", { up: open[g.id] }]}><Icon name="chevron" size={16} /></span>
                </button>
                {/if}
                {#if open[g.id] && !arrange}
                  <ul transition:slide={{ duration: prefs.motion ? 180 : 0 }}>
                    {#each g.items as it (it.id)}
                      <li class={{ paused: it.paused }}>
                        <Dot state={it.state} size="s" />
                        <div class="it">
                          <span class="selectable">{it.title}</span>
                          {#if it.detail}<span class="muted num">{it.detail}</span>{/if}
                        </div>
                        {#each it.actions.filter((a) => core.actions[a] && a !== "watchdog.run_now") as a (a)}
                          <Button busy={core.running[a]} onclick={() => request(a)}>{core.actions[a].title}</Button>
                        {/each}
                        {#if canAsk && it.state !== "ok" && !it.paused}
                          <Button kind="ghost" busy={asking === "alert:" + it.id} disabled={!!asking} onclick={() => askAgent("alert", it.id)}>{t("Спитати агента")}</Button>
                        {/if}
                        {#if it.check}
                          <button class="mini" title={it.paused ? t("Увімкнути перевірку") : t("Поставити перевірку на паузу")}
                                  aria-label={it.paused ? t("Увімкнути перевірку") : t("Поставити перевірку на паузу")}
                                  onclick={() => pauseCheck(it.check!, it.paused)}>
                            <Icon name={it.paused ? "play" : "pause"} size={15} />
                          </button>
                        {/if}
                      </li>
                    {/each}
                  </ul>
                {/if}
              </article>
            {/each}
          </div>
          <DevicesCard {toast} />
        {:else if page === "inbox"}
          <Inbox {toast} onchat={openChat} onoverview={() => (page = "overview")} onask={canAsk ? askAgent : undefined} {asking} />
        {:else if page === "jobs"}
          <Jobs {toast} />
        {:else if page === "backups"}
          <Backups {toast} />
        {:else if page === "updates"}
          <Updates {toast} onsetup={() => (page = "settings")} onchat={openChat} />
        {:else if page === "agents"}
          {#if agentView === "chats"}<Chats {toast} onsetup={isWeb ? undefined : openWizard} />{:else if agentView === "errands"}<Errands {toast} onchat={openChat} />{:else if agentView === "memory"}<Memory {toast} />{:else}<Agents {toast} />{/if}
        {:else if page === "data"}
          <Data {toast} start={sub} bind:tab={dataTab} />
        {:else if page === "journal"}
          {#if agentPage && canAsk}<AgentLog onchat={openChat} />{/if}
          <HaChangesCard {toast} canAsk={agentPage && canAsk} onchat={openChat} />
          {#if entries.length}
            <article class="card glass-2 rise jsum">
              <div class="summary two">
                <div class="tile">
                  <Ring value={(jOk / entries.length) * 100} color={jOk === entries.length ? "var(--ok)" : "var(--warn)"} size={104}>
                    <b class="num in-num">{jOk}<small>/ {entries.length}</small></b>
                  </Ring>
                  <b>{t("вдалих дій")}</b>
                  <span class="muted num">{t("з {t}", { t: stamp(entries[entries.length - 1].ts) })}</span>
                </div>
                <Stack parts={jWho} label={t("Хто діяв")} thick={16} />
              </div>
            </article>
          {/if}
          <article class="card glass-2 rise">
            {#if entries.length === 0}
              <p class="empty muted">{t("Дій ще не було. Тут з'являтиметься все, що зробили ви або агент.")}</p>
            {:else}
              <ul class="log">
                {#each entries as e (e.ts)}
                  <li>
                    <Dot state={e.ok ? "ok" : e.ok === false ? "warn" : "unknown"} size="s" />
                    <div class="it">
                      <span>{actionName(e.action, core.actions[e.action]?.title)}</span>
                      <span class="muted selectable">{e.result}</span>
                    </div>
                    {#if canAsk && e.ok !== true}<Button kind="ghost" busy={asking === "journal:" + e.ts} disabled={!!asking} onclick={() => askAgent("journal", String(e.ts))}>{t("Спитати агента")}</Button>{/if}
                    <span class="muted num">{e.actor === "ui" ? t("ви") : e.actor.startsWith("web:") ? e.actor.slice(4) : e.actor} · {stamp(e.ts)}</span>
                  </li>
                {/each}
              </ul>
            {/if}
          </article>
        {:else if page === "network"}
          <Network {toast} onsetup={() => (page = "settings")} />
        {:else if page === "settings"}
          <article class="card glass-2 rise form">
            <h3>{t("Вигляд")}</h3>
            <div class="field"><span>{t("Мова")}</span>
              <Seg bind:value={prefs.lang} label={t("Мова")}
                   options={[["system", t("Як у системі")], ["uk", "Українська"], ["en", "English"]]} />
            </div>
            <div class="field"><span>{t("Тема")}</span>
              <Seg bind:value={prefs.theme} label={t("Тема")}
                   options={[["system", t("Як у системі")], ["light", t("Світла")], ["dark", t("Темна")]]} />
            </div>
            <div class="field"><span>{t("Акцент")}</span>
              <div class="swatches">
                {#each ACCENTS as a (a.hue)}
                  <button class={["swatch", { on: prefs.hue === a.hue }]} style:--h={a.hue}
                          aria-label={t(a.name)} title={t(a.name)} onclick={() => (prefs.hue = a.hue)}></button>
                {/each}
                <input type="range" min="0" max="360" bind:value={prefs.hue} aria-label={t("Свій відтінок")} />
              </div>
            </div>
            <div class="field"><span>{t("Прозорість")}</span>
              <Seg bind:value={prefs.glass} label={t("Прозорість")} options={[[true, t("Скло")], [false, t("Суцільно")]]} />
            </div>
            <div class="field"><span>{t("Щільність")}</span>
              <Seg bind:value={prefs.compact} label={t("Щільність")} options={[[false, t("Звичайна")], [true, t("Щільна")]]} />
            </div>
            <div class="field"><span>{t("Анімації")}</span>
              <Seg bind:value={prefs.anim} label={t("Анімації")} options={[["system", t("Як у системі")], ["on", t("Увімкнено")], ["off", t("Вимкнено")]]} />
            </div>
          </article>

          <HomeLink {toast} />
          <Protect {toast} />
          <RouterLink {toast} />
          <VoiceCard {toast} agents={core.features?.agents !== false} />
          {#if !isWeb}
            <article class="card glass-2 rise form">
              <h3>{t("Майстер налаштування")}</h3>
              <div class="field"><span>{core.features?.agents !== false ? t("Перевірить кожен крок і доведе до кінця те, що лишилось, разом з агентом.") : t("Перевірить кожен крок і покаже, що лишилось.")}</span>
                <Button onclick={openWizard}>{t("Відкрити майстер")}</Button></div>
              <div class="field"><span>{t("Коротко про розділи: що де видно й що ще можна ввімкнути.")}</span>
                <Button onclick={() => (tour = true)}>{t("Перші кроки")}</Button></div>
            </article>
            <Profile {toast} />
          {/if}
          {#if isWeb}<NetAccess {toast} />{#if !inShell}<PushCard {toast} />{/if}{/if}
          <AgentRules {toast} />
          <Skills {toast} />
          {#if !isWeb}<AgentLinks {toast} />{/if}

          <Plugins {toast} />

          {#if errandPolicy !== null}
          <article class="card glass-2 rise form" style:--i={1}>
            <h3>{t("Безпека")}</h3>
            <div class="field"><span>{t("«Завжди дозволяти» в розмові доручення діє")}</span>
              <Seg value={errandPolicy} label={t("«Завжди дозволяти» в розмові доручення діє")} onchange={setErrandPolicy} disabled={policyBusy}
                   options={[["errand", t("У всіх запусках доручення")], ["run", t("Лише в цьому запуску")]]} />
            </div>
            <p class="muted">{errandPolicy === "errand"
              ? t("Дозвіл на інструмент, який ви дали в розмові доручення, запам'ятовується в самому дорученні: наступні запуски за розкладом про нього не питають. Дозволи видно на картці доручення, там же їх можна зняти; зміна задачі чи теки доручення скидає їх. Перемикання на «Лише в цьому запуску» теж скидає всі запам'ятані дозволи.")
              : t("Кожен запуск доручення починає без дозволів: агент чекатиме на вас щоразу, коли йому потрібна команда чи правка.")}</p>
            <p class="muted">{t("Дозволи на дії самого Mozok — у розділі «Агенти» → «Дозволи».")}</p>
          </article>
          {/if}
          {#if !isWeb}<TgApprove {toast} /><AdaptCard {toast} />{/if}
          {#if !isWeb || isClient}
          <article class="card glass-2 rise form" style:--i={1}>
            <h3>{t("Запуск і вікно")}</h3>
            <div class="field">
              <span>{isClient ? t("Цей комп'ютер — клієнт сервера {name}", { name: core.web.host }) : t("Цей комп'ютер — сервер")}</span>
              {#if inShell}<Button onclick={openSetup}>{isClient ? t("Змінити сервер…") : t("Зробити клієнтом…")}</Button>{/if}
            </div>
            <p class="muted">{isClient
              ? t("Дім веде сервер, тут лише його вікно. Вихід із меню значка закриває тільки цей застосунок.")
              : t("Тут працюють ядро, вартовий, завдання й агенти. Клієнт — це вікно до Mozok на іншому комп'ютері вашої мережі.")}</p>
            {#if autostart !== null}
              <div class="field"><span>{t("Запускати разом із Windows")}</span>
                <Seg value={autostart} label={t("Автозапуск")} options={[[true, t("Так")], [false, t("Ні")]]}
                     onchange={(v: boolean) => setAutostart(v)} />
              </div>
            {/if}
            <div class="field"><span>{t("Запускати згорнутим")}</span>
              <Seg bind:value={prefs.startHidden} label={t("Запускати згорнутим")} options={[[true, t("Так")], [false, t("Ні")]]} />
            </div>
            <p class="muted">{t("Вікно не відкривається, лише значок у треї. Разом із Windows Mozok завжди стартує згорнутим.")}</p>
            <div class="field"><span>{t("Коли закриваю вікно")}</span>
              <Seg bind:value={prefs.closeToTray} label={t("Закриття вікна")}
                   options={[[true, t("Сховати в трей")], [false, t("Згорнути на панель задач")]]} />
            </div>
            <p class="muted">{t("Застосунок працює далі в обох випадках; вийти можна з меню значка в треї.")}</p>
          </article>
          {/if}

          <article class="card glass-2 rise form" style:--i={2}>
            <h3>{t("Сповіщення")}</h3>
            <div class="field"><span>{muteText}</span>
              {#if st?.mute.active}
                <Button onclick={() => mute(null)}>{t("Увімкнути")}</Button>
              {:else}
                <Button onclick={() => mute(60)}>{t("Без сповіщень на годину")}</Button>
              {/if}
            </div>
            <div class="field"><span>{t("Системні сповіщення")}</span>
              <Seg bind:value={prefs.osNotify} label={t("Системні сповіщення")}
                   options={[["all", t("Запити й завершені ходи")], ["asks", t("Лише запити агентів")], ["off", t("Вимкнено")]]} />
            </div>
            <p class="muted">{t("Коли вікно Mozok не перед очима: агент просить дозволу або закінчив хід. Усе це завжди є у «Вхідних».")}</p>
            {#if !inShell && webNotify === "default" && prefs.osNotify !== "off"}
              <div class="field"><span>{t("Браузер ще не має дозволу показувати сповіщення")}</span>
                <Button onclick={() => Notification.requestPermission().then((p) => (webNotify = p))}>{t("Дозволити")}</Button></div>
            {/if}
            {#if tg}
              <h4>Telegram</h4>
              <p class="muted selectable num">
                {#if tg.source === "app"}
                  {t("Бот {bot}, чат {chat}, токен {hint}.", { bot: tg.bot ?? "", chat: tg.chat_id, hint: tg.token_hint })}
                {:else if tg.source === "legacy"}
                  {t("Працює зі старими налаштуваннями вартового: чат {chat}, токен {hint}.", { chat: tg.chat_id, hint: tg.token_hint })}
                {:else}
                  {t("Не налаштовано: сповіщення в Telegram не надходять.")}
                {/if}
              </p>
              <div class="field"><span>{t("Куди слати")}</span>
                <Seg value={tg.route} label={t("Маршрут сповіщень")}
                     options={[["ha", t("Через Home Assistant")], ["direct", t("Напряму в Telegram")]]}
                     onchange={(v: string) => v !== tg?.route && tgSave({ route: v }, t("Маршрут змінено."))} />
              </div>
              <p class="muted">
                {tg.route === "ha"
                  ? t("Сповіщення розсилає Home Assistant; напряму в Telegram іде лише «Home Assistant не відповідає».")
                  : t("Усі сповіщення йдуть одразу в чат Telegram, без Home Assistant.")}
              </p>
              <label class="field"><span>{t("Токен бота")}</span>
                <input type="password" bind:value={tgToken} autocomplete="off" spellcheck="false"
                       placeholder={tg.token_hint ? t("без змін") : "123456789:AA…"} />
              </label>
              <label class="field"><span>{t("Чат або канал")}</span>
                <input type="text" bind:value={tgChat} autocomplete="off" spellcheck="false"
                       placeholder={tg.chat_id || "-1001234567890"} />
              </label>
              <div class="row">
                {#if tg.source === "app"}
                  <Button kind="ghost" disabled={tgBusy} onclick={() => tgSave({ reset: true }, t("Повернуто старі налаштування."))}>
                    {t("Повернути старі")}
                  </Button>
                {/if}
                <div class="grow"></div>
                {#if tg.configured && core.actions["telegram.test"]}
                  <Button busy={core.running["telegram.test"]} onclick={() => request("telegram.test")}>{t("Надіслати тестове")}</Button>
                {/if}
                <Button kind="accent" busy={tgBusy} disabled={!tgToken.trim() && !tgChat.trim()}
                        onclick={() => tgSave({ token: tgToken.trim() || undefined, chat_id: tgChat.trim() || undefined }, t("Збережено. Токен перевірено в Telegram."))}>
                  {t("Зберегти")}
                </Button>
              </div>
              <p class="muted">
                {t("Токен дає @BotFather.")} {tg.secure_store
                  ? t("Він зберігається у сховищі облікових даних Windows, а не у файлі.")
                  : t("Сховище облікових даних недоступне — зберегти токен не вийде.")}
              </p>
            {/if}
          </article>

          {#if !isWeb}
          <NetAccess {toast} />
          {/if}

          {#if !isWeb || isClient}
          <article class="card glass-2 rise form" style:--i={4}>
            <h3>{t("Про застосунок")}</h3>
            <div class="field">
              <span class="num ver"><Mark size={48} /><span>Mozok {upd.version}
                <span class="muted">
                  {#if upd.status === "checking"}· {t("перевіряю оновлення…")}
                  {:else if upd.status === "none"}· {t("це найновіша версія")}
                  {:else if upd.status === "available"}· {t("є версія {v}", { v: upd.next })}
                  {:else if upd.status === "installing"}· {t("завантажую {p}%", { p: Math.round(upd.progress * 100) })}
                  {:else if upd.status === "skipped"}· {t("версію {v} пропущено: після неї ядро на цьому комп'ютері не запускалось", { v: upd.next })}
                  {:else if upd.status === "error"}· {t("не вдалося перевірити оновлення")}
                  {/if}
                </span></span>
              </span>
              {#if upd.status === "available"}
                <Button kind="accent" onclick={installUpdate}>{t("Оновити й перезапустити")}</Button>
              {:else if upd.status === "skipped"}
                <Button onclick={retrySkipped}>{t("Спробувати її ще раз")}</Button>
              {:else if upd.status !== "installing"}
                <Button busy={upd.status === "checking"} onclick={checkUpdate}>{t("Перевірити оновлення")}</Button>
              {/if}
            </div>
            {#if upd.status === "available" && upd.notes}
              <p class="muted notes selectable">{upd.notes}</p>
            {/if}
            <div class="field"><span>{t("Встановлювати оновлення самостійно")}</span>
              <Seg bind:value={prefs.autoUpdate} label={t("Автооновлення")} options={[[true, t("Так")], [false, t("Ні")]]} />
            </div>
            <p class="muted">{t("Оновлення підписані; застосунок перевіряє підпис перед встановленням. Ядро оновлюється окремо.")}</p>
            <p class="muted selectable">{t("© 2026 Vadym Slyva (Plum). Усі права захищено.")}</p>
          </article>

          {/if}
          {#if !isWeb}
          <article class="card glass-2 rise" style:--i={5}>
            <button class="card-head" aria-expanded={advanced} onclick={() => (advanced = !advanced)}>
              <h3>Advanced</h3>
              <span class={["chev", { up: advanced }]}><Icon name="chevron" size={16} /></span>
            </button>
            {#if advanced}
              <div class="adv" transition:slide={{ duration: prefs.motion ? 180 : 0 }}>
                <div class="field"><span>{t("Адреса ядра")}</span><code class="selectable">{core.info.url}</code></div>
                <div class="field"><span>{t("Файл токена")}</span><code class="selectable">{core.info.token_file}</code></div>
                <div class="field"><span>{t("З'єднання")}</span><span>{core.online ? t("є") : t("немає")}</span></div>
              </div>
            {/if}
          </article>
          {/if}
        {:else}
          <article class="card glass-2 rise soon">
            <Icon name={current.id} size={28} />
            <p>{(current as { soon?: () => string }).soon?.() ?? ""}</p>
            <p class="muted">{t("Розділ ще в роботі.")}</p>
          </article>
        {/if}
      </section>
    {/key}
  </main>
</div>
{/if}

{#if quitting}
  <Quit oncancel={() => (quitting = false)} />
{/if}
{#if pending}
  <Dialog action={pending} onconfirm={() => execute(pending!)} oncancel={() => (pending = null)} />
{/if}

{#if more}
  <Sheet title={t("Розділи")} onclose={() => (more = false)}>
    <button class="findall" onclick={() => { more = false; palette = true; }}><Icon name="search" /><span>{t("Знайти розділ, дію чи розмову")}</span></button>
    <div class="tilesheet">
      {#each restPages as p (p.id)}
        <button class={{ on: page === p.id }} aria-current={page === p.id ? "page" : undefined} aria-label={marks[p.id] ? `${p.title()}: ${marks[p.id]!.title}` : undefined} onclick={() => { page = p.id; more = false; }}>
          <Icon name={p.id} size={22} /><span>{p.title()}</span>
          {#if marks[p.id]}<i class={["count", "num", marks[p.id]!.level]} aria-hidden="true">{marks[p.id]!.n > 99 ? "99+" : marks[p.id]!.n}</i>{/if}
        </button>
      {/each}
    </div>
  </Sheet>
{/if}

<Approvals {toast} hidden={page === "inbox" || phone.current || palette} onchat={openChat} />

{#if tour}<Tour pages={pages.map((p) => p.id)} onpage={openPlace} onclose={() => (tour = false)} />{/if}

{#if palette}
  <Palette {places} text={unsent} agents={agentPage && canAsk} canAct={!isWeb || core.web.can_act} onclose={() => { palette = false; unsent = ""; }} onplace={openPlace} onaction={request} onchat={openChat} onask={askNew} />
{/if}

<div class="toasts" aria-live="polite">
  {#if voiceShown}
    <div class="toast glass-3 voice" transition:fly={{ y: 8, duration: 180 }}>
      <Dot state={voice.error ? "warn" : voice.phase === "idle" ? "ok" : "unknown"} size="s" />
      <span class="selectable">
        {#if voice.error}{voice.error}
        {:else if voice.phase === "listening"}{t("Слухаю…")}
        {:else}
          {#if voice.heard}<span class="muted block">«{voice.heard}»</span>{/if}
          {voice.phase === "thinking" ? t("Думаю…") : voice.reply}
        {/if}
      </span>
      {#if voice.phase === "speaking"}<button class="x" aria-label={t("Зупинити")} onclick={stopAudio}>×</button>{/if}
    </div>
  {/if}
  {#each toasts as note (note.id)}
    <div class="toast glass-3" transition:fly={{ y: 8, duration: 180 }}>
      <Dot state={note.ok ? "ok" : "warn"} size="s" />
      <span class="selectable">{note.text}</span>
      {#if !note.ok}
        <button class="x" aria-label={t("Закрити")} onclick={() => (toasts = toasts.filter((x) => x.id !== note.id))}>×</button>
      {/if}
    </div>
  {/each}
</div>

{#if muteMenu}
  <div class="catch" onclick={() => (muteMenu = false)} role="presentation" transition:fade={{ duration: 80 }}></div>
{/if}

<style>
  .shell { display: grid; grid-template-columns: 220px 1fr; grid-template-rows: minmax(0, 1fr); height: 100vh; height: 100dvh; }
  .grow { flex: 1; }

  /* Навігація — окрема скляна панель, що «плаває» над тлом */
  nav { display: flex; flex-direction: column; gap: var(--s1); padding: var(--s3); margin: var(--s3) 0 var(--s3) var(--s3); border-radius: var(--r-l); min-height: 0; overflow-y: auto; }
  .shell { transition: grid-template-columns 220ms var(--ease); }
  .shell.slim { grid-template-columns: 76px 1fr; }
  .slim .brand { flex-direction: column; gap: var(--s2); padding: var(--s2) 0 var(--s3); }
  .slim .brand > span, .slim .nav > span { display: none; }
  .slim .nav { justify-content: center; padding-left: 0; padding-right: 0; }
  .fold { margin-left: auto; border: 0; background: none; color: var(--faint); width: 26px; height: 26px; border-radius: 50%; display: grid; place-items: center; transition: background var(--t-fast), color var(--t-fast); }
  .slim .fold { margin-left: 0; }
  .fold:hover { background: var(--hover); color: var(--text); }
  .fold .chev { display: grid; transition: transform 220ms var(--ease); }
  .fold .chev.back { transform: rotate(180deg); }
  .brand { display: flex; align-items: center; gap: var(--s3); padding: var(--s2) var(--s3) var(--s4); font-weight: 600; font-size: var(--f-m); }
  .nav {
    display: flex; align-items: center; gap: var(--s3); padding: var(--s2) var(--s3); min-height: 38px; border: 0;
    border-radius: 999px; background: none; color: var(--muted); text-align: left;
    transition: background var(--t-fast) var(--ease), color var(--t-fast);
  }
  .nav:hover { background: var(--hover); color: var(--text); }
  .count { margin-left: auto; font-style: normal; font-size: 11px; font-weight: 700; padding: 0 7px; border-radius: 999px; background: var(--accent-soft); color: var(--accent); }
  .count.warn { background: var(--warn); color: #1b1300; }
  .count.crit { background: oklch(0.55 0.2 22); color: #fff; } /* сталий темніший червоний: білі цифри читаються в обох темах */
  .nav.active .count.info { background: var(--on-accent); color: var(--accent); }
  .nav.active .count.warn, .nav.active .count.crit { box-shadow: 0 0 0 1.5px rgb(255 255 255 / 0.7); }
  .slim .nav { position: relative; }
  .slim .count { position: absolute; top: 2px; right: 8px; padding: 0 5px; }
  .nav.active { background: var(--accent); color: var(--on-accent); font-weight: 600; box-shadow: 0 6px 18px oklch(0.7 0.13 var(--hue) / 0.28); }

  main { display: flex; flex-direction: column; min-width: 0; min-height: 0; }
  /* Сітка відступів: від краю вікна до будь-якої панелі — --s3; між панелями й картками — --s4.
     Правий відступ вмісту = 2px + смуга прокрутки 10px, тож теж --s3. */
  .bar { display: flex; align-items: center; gap: var(--s3); padding: var(--s5) var(--s3) var(--s2) var(--s4); }
  .bar :global(.seg) { margin-left: var(--s2); }
  h1 { font-size: var(--f-l); font-weight: 500; letter-spacing: -0.02em; }
  h3 { font-size: var(--f-m); font-weight: 600; }
  section { flex: 1; min-height: 0; overflow-y: auto; scrollbar-gutter: stable; padding: var(--s3) 2px var(--s3) var(--s4); display: grid; grid-auto-rows: max-content; gap: var(--s4); align-content: start; }

  /* Сторінка на всю висоту (розмови): без власної прокрутки, нижній край — на рівні бічної панелі */
  section.fill { display: flex; flex-direction: column; overflow: hidden; scrollbar-gutter: auto; padding-right: var(--s3); gap: var(--s4); }
  .mute { position: relative; z-index: 6; }
  .pill {
    display: flex; align-items: center; gap: var(--s2); padding: var(--s1) var(--s4); min-height: 36px;
    border: 0; border-radius: 999px; background: var(--hover); color: var(--muted);
    transition: background var(--t-fast) var(--ease), color var(--t-fast);
  }
  .pill:hover { color: var(--text); }
  .pill.new { background: var(--accent-soft); color: var(--accent); }
  .notes { white-space: pre-wrap; }
  .pill.on { background: color-mix(in oklch, var(--warn) 18%, transparent); color: var(--text); }
  .menu {
    position: absolute; right: 0; top: calc(100% + 6px); width: 260px; padding: var(--s1);
    border-radius: var(--r-m); display: grid;
  }
  .menu button { text-align: left; padding: var(--s2) var(--s3); border: 0; background: none; border-radius: var(--r-s); }
  .menu button:hover { background: var(--hover); }
  .menu p { padding: var(--s2) var(--s3); font-size: var(--f-xs); }
  .catch { position: fixed; inset: 0; z-index: 5; }

  /* Головна картка бере колір стану: м'який градієнт і світіння */
  .jsum { padding: var(--s4); margin-bottom: var(--s3); border-radius: var(--r-m); }
  .hero {
    --c: var(--unknown);
    display: flex; align-items: center; gap: var(--s5); padding: var(--s6) var(--s5); border-radius: var(--r-l);
    background:
      linear-gradient(120deg, color-mix(in oklch, var(--c) 26%, transparent), transparent 62%),
      rgb(var(--surface) / var(--a2));
    transition: background 400ms var(--ease);
  }
  .hero.ok { --c: var(--ok); }
  .hero.warn { --c: var(--warn); }
  .hero.crit { --c: var(--crit); }
  .headline { font-size: var(--f-xl); font-weight: 500; letter-spacing: -0.02em; line-height: 1.15; }
  .hero p { margin-top: var(--s1); }
  .rollask { max-width: 26rem; font-size: var(--f-s); }
  .ver { display: flex; align-items: center; gap: var(--s3); }

  .grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(320px, 1fr)); gap: var(--s4); align-items: start; }
  .filters { display: flex; gap: var(--s2); align-items: center; }
  .filters .grow { flex: 1; }
  .card.off { opacity: 0.5; }
  .card-head.arr { cursor: default; }
  .card-head.arr:hover { background: none; }
  .hid { font-size: var(--f-xs); }
  .arr-btn { border: 0; min-width: 30px; height: 30px; padding: 0 var(--s2); border-radius: var(--r-s); background: var(--hover); color: var(--text); font-size: var(--f-s); }
  .arr-btn.wide { min-width: 92px; }
  .arr-btn:hover:not(:disabled) { background: var(--line); }
  .arr-btn:disabled { opacity: 0.35; }
  .chip {
    padding: var(--s2) var(--s4); min-height: 36px; border: 0; border-radius: 999px; background: var(--hover);
    color: var(--muted); transition: background var(--t-fast) var(--ease), color var(--t-fast);
  }
  .chip:hover { color: var(--text); }
  .chip.on { background: var(--accent); color: var(--on-accent); font-weight: 600; }
  .card { border-radius: var(--r-m); overflow: hidden; }
  .card-head {
    display: flex; align-items: center; gap: var(--s3); width: 100%; padding: var(--s4) var(--s4);
    border: 0; background: none; text-align: left; transition: background var(--t-fast) var(--ease);
  }
  .card-head:hover { background: var(--hover); }
  .card-head h3 { flex: 1; }
  .segs { display: flex; gap: 3px; }
  .segs i { width: 6px; height: 16px; border-radius: 3px; background: var(--unknown); opacity: 0.35; transform-origin: bottom; animation: grow 500ms var(--ease) both; }
  .segs i.ok { background: var(--ok); opacity: 0.85; }
  .segs i.warn { background: var(--warn); opacity: 1; box-shadow: 0 0 8px var(--warn); }
  .segs i.crit { background: var(--crit); opacity: 1; box-shadow: 0 0 8px var(--crit); }
  .metric { font-weight: 600; font-size: var(--f-m); padding: 2px var(--s3); border-radius: 999px; background: var(--hover); }
  .metric small { font-weight: 400; color: var(--muted); font-size: var(--f-xs); }
  .chev { color: var(--faint); transition: transform var(--t-fast) var(--ease); }
  .chev.up { transform: rotate(90deg); }
  ul { list-style: none; margin: 0; padding: 0 var(--s4) var(--s3); }
  li { display: flex; align-items: center; gap: var(--s3); padding: var(--s2) 0; }
  li + li { box-shadow: inset 0 1px 0 var(--line); }
  .it { flex: 1; display: grid; min-width: 0; }
  li.paused .it { color: var(--muted); }
  /* Пауза перевірки: тиха кнопка, що проявляється на рядку під курсором або з клавіатури */
  .mini {
    display: grid; place-items: center; width: 28px; height: 28px; border: 0; border-radius: 50%;
    background: none; color: var(--faint); opacity: 0;
    transition: opacity var(--t-fast) var(--ease), background var(--t-fast), color var(--t-fast);
  }
  li:hover .mini, .mini:focus-visible, li.paused .mini { opacity: 1; }
  .mini:hover { background: var(--hover); color: var(--text); }
  .it .muted { font-size: var(--f-xs); }
  .log { padding: var(--s2) var(--s4); }
  .empty { padding: var(--s5); }

  .form { padding: var(--s4); display: grid; grid-template-columns: minmax(0, 1fr); gap: var(--s3); }
  .field { display: flex; align-items: center; justify-content: space-between; gap: var(--s4); min-height: 32px; }
  h4 { margin: var(--s2) 0 0; font-size: var(--f-s); font-weight: 600; }
  .row { display: flex; align-items: center; gap: var(--s2); }
  input[type="text"], input[type="password"] {
    width: 300px; min-height: 32px; padding: var(--s1) var(--s4); border: 0; border-radius: 999px;
    background: var(--hover); box-shadow: inset 0 0 0 1px var(--line); user-select: text; -webkit-user-select: text;
    transition: box-shadow var(--t-fast) var(--ease);
  }
  input[type="text"]:focus, input[type="password"]:focus { outline: none; box-shadow: inset 0 0 0 2px var(--accent); }
  input::placeholder { color: var(--faint); }
  .adv { padding: 0 var(--s4) var(--s3); display: grid; gap: var(--s1); }
  code { font-family: "Cascadia Mono", Consolas, monospace; font-size: var(--f-xs); color: var(--muted); }
  .swatches { display: flex; align-items: center; gap: var(--s2); }
  .swatch {
    width: 22px; height: 22px; border-radius: 50%; border: 0; background: oklch(0.68 0.13 var(--h));
    transition: transform var(--t-fast) var(--ease), box-shadow var(--t-fast);
  }
  .swatch:hover { transform: scale(1.1); }
  .swatch.on { box-shadow: 0 0 0 2px rgb(var(--surface)), 0 0 0 4px oklch(0.68 0.13 var(--h)); }
  input[type="range"] { width: 120px; accent-color: var(--accent); }

  .soon { padding: var(--s6); display: grid; gap: var(--s2); justify-items: start; color: var(--text); }
  .soon :global(svg) { color: var(--accent); margin-bottom: var(--s2); }

  .toasts { position: fixed; right: var(--s5); bottom: var(--s5); display: grid; gap: var(--s2); z-index: 36; max-width: 420px; }
  .toast { display: flex; align-items: center; gap: var(--s3); padding: var(--s3) var(--s4); border-radius: var(--r-m); }
  .x { border: 0; background: none; color: var(--muted); font-size: 16px; padding: 0 var(--s1); }
  .voice .block { display: block; font-size: var(--f-xs); }

  .waits { display: flex; align-items: center; gap: var(--s2); margin: var(--s2) var(--s3) 0; padding: var(--s2) var(--s4); min-height: 44px; border: 0; border-radius: var(--r-m); text-align: left;
           background: color-mix(in oklch, var(--warn) 16%, transparent); box-shadow: inset 0 0 0 1px color-mix(in oklch, var(--warn) 55%, transparent); }
  .waits span { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .nav kbd { margin-left: auto; font: inherit; font-size: var(--f-xs); color: var(--faint); }
  .slim .nav kbd { display: none; }
  .findall { display: flex; align-items: center; gap: var(--s3); width: 100%; margin-bottom: var(--s2); min-height: 48px; padding: 0 var(--s4); border: 0; border-radius: var(--r-m); background: var(--hover); font-size: var(--f-m); text-align: left; }
  .tilesheet { display: grid; grid-template-columns: 1fr 1fr; gap: var(--s2); }
  .tilesheet button { display: flex; align-items: center; gap: var(--s3); min-height: 56px; padding: 0 var(--s4); border: 0; border-radius: var(--r-m); background: var(--hover); font-size: var(--f-m); text-align: left; }
  .tilesheet button.on { background: var(--accent); color: var(--on-accent); }

  /* Вузький екран (телефон, вузьке вікно): навігація — нижня панель зі значків, усе в одну колонку */
  @media (max-width: 760px) {
    .shell, .shell.slim { grid-template-columns: minmax(0, 1fr); grid-template-rows: minmax(0, 1fr) auto; }
    .fold { display: none; }
    nav {
      order: 2; flex-direction: row; justify-content: space-between; gap: 0; overflow: visible;
      margin: 0 var(--s2) calc(var(--s2) + env(safe-area-inset-bottom)); padding: var(--s1);
    }
    .brand, nav .grow { display: none; }
    /* не більше п'яти кнопок (AH-213): значок, підпис під ним і число на бейджі */
    .nav, .slim .nav { flex: 1 1 0; min-width: 0; flex-direction: column; justify-content: center; gap: 2px; min-height: 52px; padding: 0 2px; border-radius: var(--r-m); position: relative; }
    .nav span, .slim .nav > span { display: block; max-width: 100%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: 11px; line-height: 1.2; }
    .nav .count, .slim .nav .count { position: absolute; top: 3px; right: auto; left: calc(50% + 6px); margin: 0; padding: 0 5px; font-size: 10px; line-height: 15px; }
    .nav .count.info { background: var(--accent); color: var(--on-accent); }
    .nav.active .count.info { background: var(--on-accent); color: var(--accent); }
    /* Шапка (AH-274): назва й сповіщення — перший рядок, вкладки — завжди другий, на всю ширину */
    .bar { padding: calc(var(--s3) + env(safe-area-inset-top)) var(--s3) var(--s1) var(--s4); flex-wrap: wrap; gap: var(--s2); }
    .bar > .grow { display: none; }
    .mute { flex: 1 1 0; min-width: 0; display: flex; justify-content: flex-end; }   /* тісно — вкорочується підпис, а не ламається рядок */
    .mute .pill { min-width: 0; }
    .mute .pill span { overflow: hidden; text-overflow: ellipsis; }
    h1 { font-size: 22px; }
    .bar :global(.seg) { order: 3; flex: 1 0 100%; margin: 0; }
    .bar .pill { padding: 0 var(--s3); min-height: 40px; white-space: nowrap; }
    section { padding: var(--s3) var(--s3) var(--s5); scrollbar-gutter: auto; }
    section { grid-template-columns: minmax(0, 1fr); }
    .hero { flex-wrap: wrap; padding: var(--s5) var(--s4); gap: var(--s3); }
    .grid { grid-template-columns: minmax(0, 1fr); }
    .field { flex-wrap: wrap; }
    .card-head { flex-wrap: wrap; }
    li { flex-wrap: wrap; justify-content: flex-end; }
    li .it { flex: 1 1 0; }
    li:has(:global(.btn)) .it { flex: 1 1 calc(100% - 90px); }   /* поруч із кнопкою тексту тісно: вона йде під нього */
    .mini { opacity: 1; width: 40px; height: 40px; }
    .chip, .arr-btn { min-height: 40px; }
    .hero :global(.btn) { flex: 1 1 100%; }
    input[type="text"], input[type="password"] { width: 100%; min-height: 40px; }
    .menu { width: min(260px, calc(100vw - 2 * var(--s3))); }
    .toasts { left: var(--s3); right: var(--s3); bottom: calc(80px + env(safe-area-inset-bottom)); max-width: none; }
  }
</style>
