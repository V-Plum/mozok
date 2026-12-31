<script lang="ts">
  import { copyText } from "$lib/menu";
  // Розмови з агентом (AH-174): власна оболонка замість термінала. Ядро веде Claude Code у режимі потоку,
  // сюди приходять готові події: текст, виклики інструментів, запити дозволів, підсумок ходу.
  import { onMount, tick } from "svelte";
  import { slide } from "svelte/transition";
  import { ApiError, chatExport, chatFile, chatNew, chatPost, chats as loadChats, chatsSearch, chatView, core, isWeb, mentions, ui, why } from "$lib/core.svelte";
  import { locale, t } from "$lib/i18n.svelte";
  import { prefs } from "$lib/prefs.svelte";
  import { phone, touch } from "$lib/phone.svelte";
  import { questionsOf } from "$lib/types";
  import { budgetText, budgetWhy } from "$lib/budget";
  import type { ActionDef, AgentLimit, AgentQuestion, ChatEvent, ChatFound, ChatMeta, ChatsInfo, ChatView, MentionItem, UndoPlan } from "$lib/types";
  import Button from "$lib/ui/Button.svelte";
  import Dialog from "$lib/ui/Dialog.svelte";
  import Diff from "$lib/ui/Diff.svelte";
  import Sheet from "$lib/ui/Sheet.svelte";
  import Ring from "$lib/ui/charts/Ring.svelte";

  // lock — показувати лише цю розмову (майстер налаштування): без списку й параметрів
  let { toast, lock = null, onsetup }: { toast: (ok: boolean, text: string) => void; lock?: string | null; onsetup?: () => void } = $props();

  let info = $state<ChatsInfo | null>(null);
  // svelte-ignore state_referenced_locally
  let active = $state<string | null>(lock ?? localStorage.getItem("cc.chat"));
  let view = $state<ChatView | null>(null);
  let events = $state<ChatEvent[]>([]);
  let draft = $state("");
  let sending = $state(false);
  let adding = $state(false);
  let form = $state({ title: "", cwd: "", model: "", effort: "", mode: "manual", role: "", snapshot: prefs.chatSnapshot, provider: "" });
  let open = $state<Record<string, boolean>>({}); // розгорнуті картки інструментів
  let ask = $state<{ def: ActionDef; run: () => void } | null>(null);
  let feed = $state<HTMLDivElement | null>(null);
  let input = $state<HTMLTextAreaElement | null>(null);
  type Att = { name: string; type: string; data: string; bytes: number; url: string };
  let atts = $state<Att[]>([]);          // вкладення до наступного повідомлення
  let picker = $state<HTMLInputElement | null>(null);
  let dragging = $state(false);
  let slim = $state(localStorage.getItem("cc.chatlist") === "1"); // список розмов згорнуто
  $effect(() => localStorage.setItem("cc.chatlist", slim ? "1" : "0"));
  const MAX_FILE = 20 * 2 ** 20;
  const sizeOf = (b: number) => (b >= 2 ** 20 ? t("{n} МБ", { n: (b / 2 ** 20).toFixed(1) }) : t("{n} КБ", { n: Math.max(1, Math.round(b / 1024)) }));
  async function addFiles(list: Iterable<File>) {
    for (const f of list) {
      if (atts.length >= 10) { toast(false, t("Щонайбільше 10 вкладень на повідомлення.")); break; }
      if (f.size > MAX_FILE) { toast(false, t("Файл «{n}» більший за 20 МБ.", { n: f.name })); continue; }
      if (!f.size) continue;
      const bytes = new Uint8Array(await f.arrayBuffer());
      let bin = "";
      for (let i = 0; i < bytes.length; i += 0x8000) bin += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
      const name = f.name || t("вставлене зображення") + "." + (f.type.split("/")[1] || "png");
      atts.push({ name, type: f.type, data: btoa(bin), bytes: f.size, url: f.type.startsWith("image/") ? URL.createObjectURL(f) : "" });
    }
  }
  function dropAtt(i: number) {
    if (atts[i].url) URL.revokeObjectURL(atts[i].url);
    atts.splice(i, 1);
  }
  function pasted(e: ClipboardEvent) {
    const files = [...(e.clipboardData?.files ?? [])];
    if (!files.length) return;            // звичайний текст вставляється як завжди
    e.preventDefault();
    addFiles(files);
  }
  function dropped(e: DragEvent) {
    e.preventDefault();
    dragging = false;
    if (e.dataTransfer?.files.length) addFiles([...e.dataTransfer.files]);
  }
  // Телефон (AH-274): перелік розмов і все другорядне з шапки — в аркушах знизу, екран — самій розмові.
  let sheet = $state<"" | "list" | "options">("");
  $effect(() => { if (!phone.current) sheet = ""; });
  let stick = true; // стрічка тримається низу, поки власник сам не прокрутив угору
  let loop = 0;

  const canAct = $derived(!isWeb || core.web.level === "full"); // розмови й термінал агентів — лише повний рівень (AH-257)
  const current = $derived(info?.chats.find((c) => c.id === active) ?? null);
  const busy = $derived(view?.chat.busy ?? false);
  // Провайдер розмови (AH-237): моделі, зусилля й ліміти — від тієї підписки, під якою вона працює.
  const isCodex = $derived(current?.provider === "codex");
  const usable = $derived(!!info && (info.available || !!info.codex?.available));
  const cli = (provider?: string) => (provider === "codex" ? "Codex" : "Claude Code");
  const fresh = $derived(form.provider || (info?.available ? "claude" : "codex"));   // з ким буде нова розмова
  const quota = $derived(isCodex ? info?.codex?.limits : info?.limits);
  const planTitle = $derived(isCodex ? t("Ліміти підписки ChatGPT, як їх востаннє повідомив Codex") : t("Ліміти підписки Claude, як їх востаннє повідомила сесія в терміналі"));
  function offer(provider: string | undefined, model: string): { models: { id: string; title: string }[]; efforts: string[] } {
    if (provider !== "codex") return { models: (info?.models ?? []).map((m) => ({ id: m, title: MODEL[m] ?? m })), efforts: info?.efforts ?? [] };
    const all = info?.codex?.models ?? [], one = all.find((m) => m.id === (model || all.find((x) => x.default)?.id));
    return { models: all, efforts: one?.efforts ?? info?.codex?.efforts ?? [] };
  }

  const MODEL: Record<string, string> = { fable: "Fable", opus: "Opus", sonnet: "Sonnet", haiku: "Haiku" };
  const roleOf = (id?: string) => info?.roles?.find((r) => r.id === id);
  // розмова з роллю (AH-235) — лише в режимах, де про зміни питають
  const modesOf = (role?: string) => (info?.modes ?? []).filter((m) => !role || m === "manual" || m === "plan");
  const modeName = (m: string, provider?: string) => (provider === "codex" && m === "acceptEdits" ? t("Правки й команди в теці без запиту") : ({
    manual: t("Питати дозволу"), default: t("Питати дозволу"), acceptEdits: t("Правки без запиту"), plan: t("План"), auto: t("Авто"),
  } as Record<string, string>)[m] ?? m);
  const effortName = (e: string) => (({ low: t("Низьке"), medium: t("Середнє"), high: t("Високе"), xhigh: t("Дуже високе"), max: t("Максимальне") } as Record<string, string>)[e] ?? e);
  const limitName = (id: string) => (id === "five_hour" ? t("5 годин") : id === "seven_day" ? t("Тиждень") : id.startsWith("seven_day_") ? t("Тиждень") + " · " + id.slice(10) : id);
  function limitTip(l: AgentLimit): string {
    if (!l.resets_at) return limitName(l.id);
    if (l.expired) return t("Вікно вже оновилось. Нове значення прийде з першим ходом сесії.");
    return t("Оновиться о {at}", { at: new Date(l.resets_at * 1000).toLocaleString(locale(), { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) });
  }
  const hhmm = (ts: number) => new Date(ts * 1000).toLocaleTimeString(locale(), { hour: "2-digit", minute: "2-digit" });
  const num = (n: number) => n.toLocaleString(locale());
  function took(ms: number | undefined): string {
    if (ms == null) return "";
    return ms < 60000 ? t("{n} с", { n: (ms / 1000).toFixed(ms < 10000 ? 1 : 0) }) : t("{m} хв {s} с", { m: Math.floor(ms / 60000), s: Math.round((ms % 60000) / 1000) });
  }

  // ---- показ: події → блоки стрічки ----
  type Block =
    | { kind: "text" | "error" | "note" | "thought" | "snapshot" | "compact" | "undo" | "branch"; ev: ChatEvent }
    | { kind: "user"; ev: ChatEvent; state?: "queued" | "lost" }
    | { kind: "tool"; ev: ChatEvent; result?: ChatEvent; ask?: ChatEvent; answer?: ChatEvent; auto?: ChatEvent; children: ChatEvent[] }
    | { kind: "result"; ev: ChatEvent };
  const blocks = $derived.by(() => {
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
  });

  function toolLine(e: ChatEvent): string {
    const i = (e.input ?? {}) as Record<string, unknown>;
    const pick = i.command ?? i.file_path ?? i.pattern ?? i.path ?? i.url ?? i.query ?? i.description ?? i.prompt ?? i.skill ?? "";
    return String(pick).split("\n")[0].slice(0, 160);
  }
  type ToolBlock = Extract<Block, { kind: "tool" }>;
  const isWaiting = (b: ToolBlock) => !!b.ask && !b.answer && !b.ask.stale && (view?.pending ?? []).includes(b.ask.req ?? "");
  const tid = (b: ToolBlock) => b.ev.tool_id ?? String(b.ev.seq);
  const RIGHTS: Record<string, () => string> = {       // дозволи, які Codex просить окремо від команд і правок
    CodexNetwork: () => t("Codex: доступ до мережі"), CodexFolderWrite: () => t("Codex: запис у будь-яку теку"), CodexPermissions: () => t("Codex: ширші права"),
    CodexInput: () => t("Codex: ввід у запущену програму"), CodexRemove: () => t("Codex: вилучити чи перейменувати файл"),
  };
  const toolName = (n: string | undefined) => RIGHTS[n ?? ""]?.() ?? (n ?? "").replace(/^mcp__([^_]+(?:_[^_]+)*?)__/, "$1 · ");
  const pretty = (v: unknown) => (typeof v === "string" ? v : JSON.stringify(v, null, 2));
  // Правка файла: показуємо «було / стало», а не дані інструмента. Поки чекаємо на рішення — диф самого запиту: він про всі файли.
  const diffOf = (b: ToolBlock) => (isWaiting(b) ? b.ask?.diff ?? b.ev.diff : b.ev.diff ?? b.ask?.diff);
  // Тимчасові дозволи розмови (AH-240): показуємо те, що називає ядро, — його годинник вирішує, чи дозвіл ще діє.
  const temps = $derived(Object.entries(current?.allow_until ?? {}).sort((a, b) => a[1] - b[1]));
  $effect(() => {                // коли спливає найближчий — перечитати розмови (не частіше ніж раз на 20 с)
    if (!temps.length) return;
    const id = setTimeout(() => refreshList(), Math.min(2 ** 31 - 1, Math.max(20000, temps[0][1] * 1000 - Date.now() + 1500)));
    return () => clearTimeout(id);
  });
  const rawToo = (b: ToolBlock) => !!(diffOf(b)?.cut || diffOf(b)?.more || (isWaiting(b) && !b.ask?.diff));   // диф неповний — сирі дані інструмента теж на виду
  // Нова модель може не мати вибраного зусилля: тоді воно повертається до типового разом із моделлю.
  function pickModel(model: string) {
    const keeps = !current?.effort || offer(current?.provider, model).efforts.includes(current.effort);
    post({ options: { model, ...(keeps ? {} : { effort: "" }) } });
  }
  const staleLimits = $derived(isCodex
    ? t("Mozok зараз не має свіжих даних про ліміт підписки: Codex надсилає їх під час ходу. Межа ліміту може спрацювати запізно або не спрацювати. Межі часу й кроків діють завжди.")
    : t("Mozok зараз не має свіжих даних про ліміт підписки: їх дає сесія в терміналі, поки працює. Межа ліміту може спрацювати запізно або не спрацювати. Межі часу й кроків діють завжди."));
  const isAgent = (b: ToolBlock) => b.ev.name === "Agent" || b.ev.name === "Task";
  const agentLine = (e: ChatEvent) => { const i = (e.input ?? {}) as Record<string, unknown>; return String(i.description ?? i.prompt ?? "").split("\n")[0].slice(0, 160); };
  const agentKind = (e: ChatEvent) => String(((e.input ?? {}) as Record<string, unknown>).subagent_type ?? "");
  // Питання агента з варіантами (AH-222): вибір кнопками, свій варіант — текстом. Одне питання з одним вибором — одразу.
  let picks = $state<Record<string, string[]>>({});
  let own = $state<Record<string, string>>({});
  const qk = (b: ToolBlock, k: number) => (b.ask?.req ?? "") + ":" + k;
  const qValue = (b: ToolBlock, k: number) => [...(picks[qk(b, k)] ?? []), (own[qk(b, k)] ?? "").trim()].filter(Boolean).join(", ");
  const qReady = (b: ToolBlock) => questionsOf(b.ask?.input).every((_, k) => qValue(b, k));
  function qPick(b: ToolBlock, k: number, q: AgentQuestion, label: string) {
    const key = qk(b, k), cur = picks[key] ?? [];
    if (q.multiSelect) picks[key] = cur.includes(label) ? cur.filter((x) => x !== label) : [...cur, label];
    else {
      picks[key] = [label];
      own[key] = "";
      if (questionsOf(b.ask?.input).length === 1) qSend(b);
    }
  }
  let qSent = $state<Record<string, boolean>>({});   // відповідь уже в дорозі: другий клік не шле її вдруге
  async function qSend(b: ToolBlock, skip = false) {
    const req = b.ask?.req ?? "";
    if (qSent[req] || (!skip && !qReady(b))) return;
    qSent[req] = true;
    await post({ answer: skip ? { req, allow: false }
      : { req, allow: true, answers: Object.fromEntries(questionsOf(b.ask?.input).map((_, k) => [String(k), qValue(b, k)])) } });
    delete qSent[req];
  }
  // План агента (AH-223): затвердити або повернути із зауваженнями. Правил «завжди» для плану не буває.
  let remarks = $state<Record<string, string>>({});
  async function planSend(b: ToolBlock, allow: boolean) {
    const req = b.ask?.req ?? "";
    if (qSent[req]) return;
    qSent[req] = true;
    const note = (remarks[req] ?? "").trim();
    const sent = await post({ answer: { req, allow, ...(allow ? {} : { message: note }) } });
    // Затвердили із зауваженнями — вони не губляться: ідуть агентові окремим повідомленням одразу після згоди.
    if (sent && allow && note) await post({ send: t("Зауваження до затвердженого плану:") + "\n" + note });
    if (sent) delete remarks[req];
    delete qSent[req];
  }
  const asksQuestion = $derived(blocks.some((b) => b.kind === "tool" && isWaiting(b) && !!b.ask?.question));
  // Перші рядки виводу — одразу під карткою, як у терміналі; решта — за клацанням.
  function peek(text: string | undefined): string {
    const rows = (text ?? "").trim().split("\n");
    return rows.slice(0, 3).map((r) => r.slice(0, 220)).join("\n") + (rows.length > 3 ? "\n…" : "");
  }
  // Що агент робить просто зараз і скільки це триває. Годинник ядра може відрізнятись від нашого — зсув беремо з відповіді.
  let clock = $state(Date.now() / 1000);
  let skew = 0;
  const secs = (since: number | undefined) => (since ? Math.max(0, Math.round(clock - skew - since)) : 0);
  const span = (n: number) => (n < 60 ? t("{n} с", { n }) : t("{m} хв {s} с", { m: Math.floor(n / 60), s: n % 60 }));
  const phaseText = $derived.by(() => {
    const ph = view?.phase;
    if (ph?.what === "stopping") return t("Зупиняється");
    if (view?.pending.length) return asksQuestion ? t("Чекає вашої відповіді") : t("Чекає вашого дозволу");
    if (ph?.what === "compacting") return t("Стискає розмову");
    if (ph?.what === "thinking") return t("Думає");
    if (ph?.what === "writing") return t("Пише відповідь");
    if (ph?.what === "tool") return ph.name === "Agent" || ph.name === "Task" ? t("Працює субагент") : t("Виконує {tool}", { tool: toolName(ph.name) });
    return t("Чекає на модель");
  });
  const running = $derived(busy ? blocks.filter((b) => b.kind === "tool" && isAgent(b) && !b.result).length : 0);

  // Список справ агента: останній виклик TodoWrite у головній розмові.
  type Todo = { content: string; status: string; activeForm?: string };
  const todos = $derived.by((): Todo[] => {
    for (let k = events.length - 1; k >= 0; k--) {
      const e = events[k];
      if (e.kind === "tool" && e.name === "TodoWrite" && !e.parent) {
        const list = ((e.input ?? {}) as { todos?: unknown }).todos;
        return Array.isArray(list) ? list.filter((x): x is Todo => !!x && typeof x === "object" && typeof (x as Todo).content === "string") : [];
      }
    }
    return [];
  });
  const todoDone = $derived(todos.filter((x) => x.status === "completed").length);
  let todoOpen = $state(localStorage.getItem("cc.chattodo") !== "0");
  $effect(() => localStorage.setItem("cc.chattodo", todoOpen ? "1" : "0"));

  // ---- назва, правила, пошук, мініатюри ----
  let renaming = $state(false);
  let newTitle = $state("");
  function rename() {
    const v = newTitle.trim();
    renaming = false;
    if (v && current && v !== current.title) post({ options: { title: v } });
  }
  // Поле назви бере фокус саме: з аркуша `autofocus` не спрацьовує, бо фокус ще в ньому, а без фокуса не було б і виходу з поля.
  function grab(node: HTMLInputElement) { tick().then(() => { node.focus(); node.select(); }); }
  let rulesOpen = $state(false);
  // Бюджет ходу (AH-239): панель під шапкою; поля — рядки, щоб порожнє означало «без межі».
  let budgetOpen = $state(false);
  let bud = $state<Record<"minutes" | "steps" | "limit", string | number | null>>({ minutes: "", steps: "", limit: "" });
  function openBudget() {
    budgetOpen = !budgetOpen;
    const b = current?.budget ?? {};
    bud = { minutes: String(b.minutes ?? ""), steps: String(b.steps ?? ""), limit: String(b.limit ?? "") };
  }
  const budNum = (s: string | number | null) => (String(s ?? "").trim() === "" ? 0 : Number(s));
  const budBad = $derived((["minutes", "steps", "limit"] as const).some((k) => {
    const v = budNum(bud[k]);
    return !Number.isInteger(v) || v < 0 || v > (info?.budget_max?.[k] ?? Infinity);
  }));
  async function saveBudget(clear = false) {
    if (await post({ options: { budget: clear ? {} : { minutes: budNum(bud.minutes), steps: budNum(bud.steps), limit: budNum(bud.limit) } } })) budgetOpen = false;
  }

  let finding = $state(false);
  let q = $state("");
  let hits = $state(0);
  let hit = $state(0);
  let findBox = $state<HTMLInputElement | null>(null);
  let ranges: Range[] = [];
  const canMark = typeof CSS !== "undefined" && "highlights" in CSS && typeof Highlight !== "undefined";
  function scan() {
    ranges = [];
    const needle = q.trim().toLowerCase();
    if (feed && finding && needle) {
      const walk = document.createTreeWalker(feed, NodeFilter.SHOW_TEXT);
      for (let n = walk.nextNode(); n && ranges.length < 2000; n = walk.nextNode()) {
        const text = (n.nodeValue ?? "").toLowerCase();
        for (let at = text.indexOf(needle); at >= 0; at = text.indexOf(needle, at + needle.length)) {
          const r = document.createRange();
          r.setStart(n, at); r.setEnd(n, at + needle.length);
          ranges.push(r);
        }
      }
    }
    hits = ranges.length;
    if (hit >= hits) hit = Math.max(0, hits - 1);
    paint();
  }
  function paint() {
    if (!canMark) return;
    CSS.highlights.delete("chat-find"); CSS.highlights.delete("chat-find-now");
    if (!ranges.length) return;
    CSS.highlights.set("chat-find", new Highlight(...ranges));
    CSS.highlights.set("chat-find-now", new Highlight(ranges[hit]));
  }
  function step(d: number, scroll = true) {
    if (!hits) return;
    hit = (hit + d + hits) % hits;
    paint();
    if (scroll) {
      stick = false;
      const box = ranges[hit].getBoundingClientRect(), view = feed!.getBoundingClientRect();
      feed!.scrollTo({ top: feed!.scrollTop + box.top - view.top - view.height / 2, behavior: prefs.motion ? "smooth" : "instant" });
    }
  }
  function find(on: boolean, focus = true) {
    finding = on;
    if (on && focus) tick().then(() => { findBox?.focus(); findBox?.select(); });
    else if (!on) { q = ""; hit = 0; }
  }
  // Пошук у всіх розмовах (AH-228): шукає ядро, результат відкриває розмову з уже підсвіченим запитом.
  let look = $state("");
  let found = $state<ChatFound[] | null>(null);
  let asked = 0;
  $effect(() => {
    const text = look.trim();
    const mine = ++asked;
    if (text.length < 2) { found = null; return; }
    const timer = setTimeout(() => chatsSearch(text).then((r) => { if (mine === asked) found = r; }).catch((e) => { if (mine === asked) { found = []; toast(false, why(e, t("Ядро не відповіло."))); } }), 220);
    return () => clearTimeout(timer);
  });
  let wanted: { chat: string; q: string; seq: number } | null = null;   // куди стати, коли стрічка завантажиться
  function goTo(chat: string, match = "", seq = 0) {
    adding = false; sheet = "";
    wanted = match ? { chat, q: match, seq } : null;
    if (active !== chat) active = chat;
    else if (match && view?.chat.id === chat) land();      // стрічка ще вантажиться — стане follow()
  }
  function land() {
    const w = wanted;
    if (!w || w.chat !== active) return;
    wanted = null;
    find(true, false);
    const card = blocks.find((b): b is ToolBlock => b.kind === "tool" && (b.ask?.seq === w.seq || b.answer?.seq === w.seq));
    if (card) open[tid(card)] = true;       // план і відповідь на питання живуть у картці: розгортаємо, щоб збіг було видно
    const spot = String(card?.ev.seq ?? w.seq);
    lastQ = q = w.q;                        // не перший збіг у стрічці, а саме знайдена репліка
    tick().then(() => {
      scan();
      const at = ranges.findIndex((r) => r.startContainer.parentElement?.closest<HTMLElement>("[data-seq]")?.dataset.seq === spot);
      hit = Math.max(0, at);
      if (at >= 0) step(0);
      else { stick = false; (feed?.querySelector(`[data-seq="${spot}"]`) ?? null)?.scrollIntoView({ block: "center" }); }   // збіг розірвано форматуванням: стаємо на саму репліку
    });
  }
  // Експорт (AH-228): спершу показуємо, що саме піде назовні.
  let exported = $state<{ name: string; text: string; messages: number; hidden: number } | null>(null);
  let exporting = $state(false);
  async function exportChat() {
    if (!active || exporting) return;
    exporting = true;
    try { exported = await chatExport(active); } catch (e) { toast(false, why(e, t("Ядро не відповіло."))); } finally { exporting = false; }
  }
  function saveExport() {
    if (!exported) return;
    const url = URL.createObjectURL(new Blob([exported.text], { type: "text/markdown;charset=utf-8" }));
    const a = Object.assign(document.createElement("a"), { href: url, download: exported.name });
    document.body.append(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 30000);
  }
  let lastQ = "";
  $effect(() => {                           // збіги перераховуються, коли змінився запит чи сама стрічка
    void q; void finding; void events.length; void JSON.stringify(open);
    tick().then(() => {
      const fresh = q !== lastQ;            // до збігу прокручуємо лише на новий запит, а не на кожну подію
      lastQ = q;
      if (fresh) hit = 0;
      scan();
      if (fresh && hits) step(0);
    });
  });
  function hotkey(e: KeyboardEvent) {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "f" && current && !adding) { e.preventDefault(); find(true); }
  }

  const thumbs = new Map<string, Promise<string>>();   // мініатюри відкритої розмови: ім'я файла → посилання
  function dropThumbs() {
    for (const u of thumbs.values()) u.then((x) => URL.revokeObjectURL(x)).catch(() => {});
    thumbs.clear();
  }
  function thumb(node: HTMLImageElement, name: string) {
    const id = active;
    if (!id) return;
    if (!thumbs.has(name)) thumbs.set(name, chatFile(id, name));
    thumbs.get(name)!.then((u) => { if (id === active) node.src = u; }).catch(() => { node.hidden = true; });
  }
  let zoom = $state<string | null>(null);
  function clicked(e: MouseEvent) {          // кнопки всередині розміченого тексту відповіді: копіювати блок коду
    const btn = (e.target as HTMLElement).closest<HTMLButtonElement>("button.copy");
    if (!btn) return;
    const code = btn.parentElement?.querySelector("code")?.textContent ?? "";
    copyText(code).then(() => {
      btn.textContent = t("скопійовано");
      setTimeout(() => (btn.textContent = t("копіювати")), 1400);
    }).catch(() => toast(false, t("Не вдалося скопіювати.")));
  }

  // Проста власна підсвітка коду: коментарі, рядки, числа, ключові слова. Невідома мова — без підсвітки.
  const HASH = new Set(["py", "python", "sh", "bash", "shell", "zsh", "yaml", "yml", "toml", "ps1", "powershell", "ruby", "rb", "ini", "dockerfile", "make", "r"]);
  const SLASH = new Set(["js", "javascript", "ts", "typescript", "jsx", "tsx", "json", "jsonc", "rust", "rs", "go", "c", "cpp", "h", "java", "cs", "csharp", "kotlin", "swift", "php", "svelte", "css", "scss", "gdscript"]);
  const WORDS = "and|as|async|await|break|case|catch|class|const|continue|def|default|del|do|elif|else|enum|except|export|extends|False|false|finally|fn|for|from|func|function|if|impl|import|in|interface|is|lambda|let|loop|match|mod|mut|new|nil|None|not|null|or|pass|pub|raise|return|self|static|struct|switch|then|this|throw|trait|True|true|try|type|undefined|use|var|void|while|with|yield|echo|fi|done|esac|local|param";
  function hl(code: string, lang: string, esc: (s: string) => string): string {
    const l = lang.toLowerCase();
    const hash = HASH.has(l), slash = SLASH.has(l);
    if (!hash && !slash) return esc(code);
    const comment = hash ? /#[^\n]*/ : l === "css" || l === "json" ? /\/\*[\s\S]*?\*\// : /\/\/[^\n]*|\/\*[\s\S]*?\*\//;
    const text = /"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'|`(?:\\.|[^`\\])*`/;
    const re = new RegExp(`(${comment.source})|(${text.source})|\\b(\\d+(?:\\.\\d+)?)\\b|\\b(${WORDS})\\b`, "g");
    let out = "", last = 0;
    for (let m = re.exec(code); m; m = re.exec(code)) {
      if (!m[0]) { re.lastIndex++; continue; }
      out += esc(code.slice(last, m.index)) + `<span class="${m[1] ? "c" : m[2] ? "s" : m[3] ? "n" : "k"}">${esc(m[0])}</span>`;
      last = m.index + m[0].length;
    }
    return out + esc(code.slice(last));
  }

  // Невеликий безпечний розбір Markdown: спершу все екранується, далі лише власні теги.
  function md(src: string): string {
    const esc = (s: string) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
    const inline = (s: string) => esc(s)
      .replace(/`([^`\n]+)`/g, "<code>$1</code>")
      .replace(/\*\*([^*\n]+)\*\*/g, "<b>$1</b>")
      .replace(/(^|[\s(])\*([^*\n]+)\*(?=[\s).,;:!?]|$)/g, "$1<i>$2</i>")
      .replace(/\[([^\]\n]+)\]\((https?:\/\/[^)\s]+)\)/g, "$1 <span class=\"url\">($2)</span>");
    const html: string[] = [];
    let list: "ul" | "ol" | null = null, para: string[] = [];
    const flushP = () => { if (para.length) { html.push(`<p>${para.map(inline).join("<br>")}</p>`); para = []; } };
    const flushL = () => { if (list) { html.push(`</${list}>`); list = null; } };
    const lines = src.replace(/\r/g, "").split("\n");
    for (let k = 0; k < lines.length; k++) {
      const ln = lines[k];
      if (ln.trimStart().startsWith("```")) {
        flushP(); flushL();
        const body: string[] = [], lang = /^```\s*([\w+#.-]*)/.exec(ln.trimStart())?.[1] ?? "";
        for (k++; k < lines.length && !lines[k].trimStart().startsWith("```"); k++) body.push(lines[k]);
        html.push(`<div class="code">${lang ? `<span class="lang">${esc(lang)}</span>` : ""}<button class="copy" type="button">${esc(t("копіювати"))}</button><pre><code>${hl(body.join("\n"), lang, esc)}</code></pre></div>`);
        continue;
      }
      const h = /^(#{1,4})\s+(.*)$/.exec(ln), li = /^\s*([-*•]|\d+[.)])\s+(.*)$/.exec(ln);
      if (h) { flushP(); flushL(); html.push(`<h4>${inline(h[2])}</h4>`); }
      else if (li) {
        flushP();
        const kind = /\d/.test(li[1]) ? "ol" : "ul";
        if (list !== kind) { flushL(); html.push(`<${kind}>`); list = kind; }
        html.push(`<li>${inline(li[2])}</li>`);
      } else if (/^\s*\|.*\|\s*$/.test(ln)) {               // таблиця — рядками моноширинно, без розбору
        flushP(); flushL();
        const rows = [ln];
        while (k + 1 < lines.length && /^\s*\|.*\|\s*$/.test(lines[k + 1])) rows.push(lines[++k]);
        html.push(`<pre class="table"><code>${esc(rows.filter((r) => !/^\s*\|[\s:|-]+\|\s*$/.test(r)).join("\n"))}</code></pre>`);
      } else if (!ln.trim()) { flushP(); flushL(); }
      else { flushL(); para.push(ln); }
    }
    flushP(); flushL();
    return html.join("");
  }

  // ---- зв'язок ----
  const samePath = (a: string, b: string) => a.trim().replace(/[\\/]+$/, "").replace(/\//g, "\\").toLowerCase() === b.trim().replace(/[\\/]+$/, "").replace(/\//g, "\\").toLowerCase();
  async function refreshList() {
    if (!core.online) return;
    try {
      info = await loadChats();
      if (lock) return;
      if (active && !info.chats.some((c) => c.id === active)) active = null;
      if (!active && info.chats.length) active = info.chats[info.chats.length - 1].id;
    } catch {}
  }
  function apply(v: ChatView, reset = false) {
    events = reset ? v.events : [...events, ...v.events.filter((e) => !events.length || e.seq > events[events.length - 1].seq)];
    if (v.now) skew = Date.now() / 1000 - v.now;
    view = v;
    if (info) info.chats = info.chats.map((c) => (c.id === v.chat.id ? v.chat : c));
  }
  async function follow(id: string) {
    const mine = ++loop;
    events = []; view = null; stick = true;
    dropThumbs(); renaming = false; rulesOpen = false; budgetOpen = false; zoom = null;
    for (;;) {
      try {
        const first = await chatView(id, 0);
        if (mine !== loop) return;            // поки вантажилась, відкрили іншу
        apply(first, true);
        if (wanted?.chat === id) tick().then(land);
        break;
      } catch (e) {
        if (e instanceof ApiError && e.status === 404) return;      // розмови вже немає
        await new Promise((r) => setTimeout(r, 2000));
        if (mine !== loop) return;
      }
    }
    while (mine === loop) {
      try {
        const v = await chatView(id, events.length ? events[events.length - 1].seq : 0, (view as ChatView | null)?.rev ?? -1, 20);
        if (mine !== loop) return;
        apply(v);
      } catch {
        await new Promise((r) => setTimeout(r, 2000));
        if (!core.online) await new Promise((r) => setTimeout(r, 3000));
      }
    }
  }
  // Стрічка тримається низу: і коли приходить нове, і коли сама стрічка з'явилась пізніше за дані.
  let shownFor = "";
  $effect(() => {
    void events.length; void view?.partial; void view?.pending.length;
    if (!feed || !stick) return;
    const first = shownFor !== active;
    shownFor = active ?? "";
    tick().then(() => feed?.scrollTo({ top: feed.scrollHeight, behavior: first || !prefs.motion ? "instant" : "smooth" }));
  });
  $effect(() => { void active; mentionClose(); });      // підказка згадок належить розмові, де її набирали
  $effect(() => {
    if (active) {
      if (!lock) localStorage.setItem("cc.chat", active);
      follow(active);
    } else {
      loop++;
      view = null; events = [];
    }
  });

  // Вхідна скринька (AH-209): відкрита розмова — її запити видно тут; побачений підсумок ходу перестає бути новиною.
  $effect(() => {
    ui.chat = adding ? "" : (active ?? "");
    return () => { ui.chat = ""; };
  });
  $effect(() => {
    if (ui.openChat && info?.chats.some((c) => c.id === ui.openChat)) {
      adding = false; wanted = null; active = ui.openChat; ui.openChat = "";
      if (ui.draft?.chat === active) { draft = draft.trim() ? draft + "\n\n" + ui.draft.text : ui.draft.text; ui.draft = null; }
    }
  });
  const seenSent = new Map<string, number>();   // seq рахується в кожній розмові окремо
  function seenNow() {
    if (!active || !canAct || !view?.chat.unread || document.visibilityState !== "visible" || !document.hasFocus()) return;
    const last = events.findLast((e) => e.kind === "result" || e.kind === "error");
    const id = active;
    if (!last || last.seq <= (seenSent.get(id) ?? 0)) return;
    seenSent.set(id, last.seq);
    chatPost(id, { seen: last.seq, after: events[events.length - 1].seq }).then((v) => { if (id === active) apply(v); }).catch(() => { seenSent.delete(id); });
  }
  $effect(() => { void events.length; void view?.chat.unread; void active; seenNow(); });

  async function send() {
    const text = draft.trim();
    if ((!text && !atts.length) || !active || sending) return;    // агент зайнятий — повідомлення стане в чергу
    mentionClose();
    sending = true;
    stick = true;
    try {
      apply(await chatPost(active, { send: text, after: events.length ? events[events.length - 1].seq : 0,
        ...(atts.length ? { files: atts.map(({ name, type, data }) => ({ name, type, data })) } : {}) }));
      draft = "";
      for (const a of atts) if (a.url) URL.revokeObjectURL(a.url);
      atts = [];
      tick().then(grow);
    } catch (e) {
      toast(false, why(e, t("Ядро не відповіло.")));
    } finally {
      sending = false;
    }
  }
  async function post(body: Record<string, unknown>): Promise<boolean> {
    if (!active) return false;
    try {
      const r = await chatPost(active, { ...body, after: events.length ? events[events.length - 1].seq : 0 });
      if ("chats" in r && !("chat" in r)) { info = r; active = null; refreshList(); } else apply(r);
      return true;
    } catch (e) {
      toast(false, why(e, t("Ядро не відповіло.")));
      return false;
    }
  }
  async function create() {
    try {
      info = await chatNew({ title: form.title, cwd: form.cwd, model: form.model, effort: form.effort, mode: form.mode, snapshot: form.snapshot, provider: fresh, ...(form.role ? { role: form.role } : {}) });
      prefs.chatSnapshot = form.snapshot;                    // вибір запам'ятовується для наступних розмов
      active = info.opened ?? null;
      adding = false;
      form = { title: "", cwd: "", model: "", effort: "", mode: "manual", role: "", snapshot: prefs.chatSnapshot, provider: form.provider };
      tick().then(() => input?.focus());
    } catch (e) {
      toast(false, why(e, t("Ядро не відповіло.")));
    }
  }
  // Скасування правок і гілка (AH-225). Спершу ядро каже, що саме буде зроблено й чого скасувати не можна; потім — підтвердження.
  async function undoFrom(seq: number) {
    if (!active) return;
    let plan: UndoPlan | undefined;
    try {
      const r = await chatPost(active, { undo: { seq }, after: events.length ? events[events.length - 1].seq : 0 }) as ChatView & ChatsInfo & { undo?: UndoPlan };
      apply(r); plan = r.undo;
    } catch (e) { toast(false, why(e, t("Ядро не відповіло."))); return; }
    if (!plan) return;
    const back = plan.files.filter((f) => f.do === "restore"), gone = plan.files.filter((f) => f.do === "delete"), stay = plan.files.filter((f) => f.do === "none");
    const beyond = [plan.shell ? t("команд оболонки — {n}", { n: plan.shell }) : "", plan.tools.length ? t("дії через інструменти ({list})", { list: plan.tools.join(", ") }) : "",
      plan.agents ? t("робота підагентів поза правками файлів") : ""].filter(Boolean).join("; ");
    if (!back.length && !gone.length) {
      toast(false, (stay.length ? t("Жодного файла повернути не можна: {why}.", { why: [...new Set(stay.map((f) => f.reason ?? ""))].filter(Boolean).join("; ") }) : t("Правок файлів від цього повідомлення Mozok не бачив."))
        + (beyond ? " " + t("Не скасовується: {what}.", { what: beyond }) : ""));
      return;
    }
    const list = (rows: UndoPlan["files"], note = false) => rows.map((f) => "• " + f.path + (note && f.reason ? " — " + f.reason : "")).join("\n");   // усі: підтверджують те, що бачать
    const parts = [
      back.length ? t("Повернути попередній вміст ({n}):", { n: back.length }) + "\n" + list(back) : "",
      gone.length ? t("Прибрати файли, яких до цього не було ({n}):", { n: gone.length }) + "\n" + list(gone) : "",
      stay.length ? t("Лишаться як є ({n}):", { n: stay.length }) + "\n" + list(stay, true) : "",
      t("Не скасовується: {what}.", { what: beyond || t("усе, що агент зробив не правкою файла (файли, записані командами, дії в домі)") }),
      t("Теперішні версії файлів Mozok спершу збереже в {dir}. Агент дізнається про скасування з вашим наступним повідомленням.", { dir: plan.kept_in }),
    ].filter(Boolean);
    ask = {
      def: { id: "chats.undo", title: t("Скасувати правки файлів"), risk: "confirm", target: t("від повідомлення о {t}", { t: hhmm(plan.t) }), running: false, summary: parts.join("\n\n") },
      run: async () => { ask = null; if (await post({ undo: { seq, apply: true, plan: plan.plan } })) toast(true, t("Правки файлів скасовано.")); },
    };
  }
  async function branchFrom(seq: number) {
    if (!active) return;
    try {
      const r = await chatPost(active, { branch: seq }) as ChatsInfo;
      info = r;
      if (r.opened) { adding = false; active = r.opened; tick().then(() => input?.focus()); }
    } catch (e) { toast(false, why(e, t("Ядро не відповіло."))); }
  }
  function close(c: ChatMeta) {
    ask = {
      def: { id: "chats.close", title: t("Закрити розмову"), risk: "confirm", target: c.title, running: false,
        summary: t("Розмова зникне зі списку Mozok разом з її стрічкою. Сама сесія {cli} лишиться у його сховищі.", { cli: cli(c.provider) }) },
      run: () => { ask = null; post({ close: true }); },
    };
  }
  // Згадки через @ (AH-226): підказка під час набору; у текст іде точний ідентифікатор — id сутності чи шлях файла.
  let mention = $state<{ at: number; q: string; items: MentionItem[]; sel: number; moved: boolean } | null>(null);
  let mentionSeq = 0, mentionTimer: ReturnType<typeof setTimeout> | undefined, mentionBlur: ReturnType<typeof setTimeout> | undefined;
  function mentionClose() {
    clearTimeout(mentionTimer); clearTimeout(mentionBlur);
    mention = null; mentionSeq++;
  }
  function mentionScan() {
    clearTimeout(mentionTimer); clearTimeout(mentionBlur);
    const caret = input?.selectionStart ?? draft.length;
    const m = /(^|[\s(])@([^\s@`]{1,60})$/.exec(draft.slice(0, caret));
    if (!m || !active) { mentionClose(); return; }
    const q = m[2], at = caret - q.length - 1, seq = ++mentionSeq, chat = active;
    mentionTimer = setTimeout(async () => {
      try {
        const items = await mentions(q, chat);
        if (seq !== mentionSeq || chat !== active) return;          // поки шукали, текст або розмова змінились
        mention = items.length ? { at, q, items, sel: 0, moved: false } : null;
      } catch { if (seq === mentionSeq) mention = null; }
    }, 140);
  }
  async function mentionPick(it: MentionItem) {
    if (!mention) return;
    // Слово беремо з живого тексту: поки підказка висіла, його могли дописати — тоді замінюємо все слово, а не шматок.
    const at = mention.at, word = /^@[^\s@`]*/.exec(draft.slice(at))?.[0] ?? "";
    if (!word.startsWith("@" + mention.q)) { mentionClose(); return; }    // текст уже інший — не псувати його
    const put = "`" + it.id + "` ", pos = at + put.length;
    draft = draft.slice(0, at) + put + draft.slice(at + word.length).replace(/^ /, "");
    mentionClose();
    await tick();
    input?.focus(); input?.setSelectionRange(pos, pos); grow();
  }
  const mentionKind = (k: string) => (({ automation: t("автоматизація"), entity: t("сутність"), file: t("файл") } as Record<string, string>)[k] ?? k);
  function key(e: KeyboardEvent) {
    if (mention && !e.isComposing) {
      const n = mention.items.length;
      if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); mention.sel = (mention.sel + (e.key === "ArrowDown" ? 1 : n - 1)) % n; mention.moved = true; return; }
      // Tab вставляє завжди; Enter — лише коли рядок обрано стрілками, інакше він, як і всюди, надсилає повідомлення.
      if (e.key === "Tab" || (e.key === "Enter" && !e.shiftKey && mention.moved)) { e.preventDefault(); mentionPick(mention.items[mention.sel]); return; }
      if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); mentionClose(); return; }
    }
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing && !(touch.current && !e.ctrlKey && !e.metaKey)) {   // на дотику Enter — новий рядок
      e.preventDefault();
      send();
    }
  }
  function grow() {
    if (!input) return;
    input.style.height = "auto";
    input.style.height = Math.min(input.scrollHeight, 220) + "px";
  }
  $effect(() => { void [draft, busy, atts.length]; tick().then(grow); });   // поруч з'являються кнопки — поле вужчає, рядків більшає
  function scrolled() {
    if (feed) stick = feed.scrollHeight - feed.scrollTop - feed.clientHeight < 60;
  }
  const hints = $derived.by(() => {
    if (!draft.startsWith("/") || /\s/.test(draft)) return [];
    const q = draft.slice(1).toLowerCase();
    return (view?.info.commands ?? []).filter((c) => c.toLowerCase().includes(q)).slice(0, 8);
  });
  // Що видно з телефона, поки аркуші закриті: чекають інші розмови; межа близько або дані про неї несвіжі.
  const others = $derived.by(() => {
    const rest = (info?.chats ?? []).filter((c) => c.id !== active);
    return { wait: rest.reduce((n, c) => n + c.waiting, 0), news: rest.some((c) => c.unread) };
  });
  const alarm = $derived(!!current?.budget_blind || !!quota?.items.some((l) => !l.expired && l.used >= 85));
  const ctx = $derived(view?.info.context_tokens && view.info.context_window ? (view.info.context_tokens / view.info.context_window) * 100 : null);

  $effect(() => {
    if (core.online && !info) refreshList(); // зв'язок з ядром з'явився пізніше за сторінку — не чекати наступного такту
  });
  onMount(() => {
    const iv = setInterval(refreshList, 8000);
    const sec = setInterval(() => { if (busy) clock = Date.now() / 1000; }, 1000);
    return () => { clearInterval(iv); clearInterval(sec); loop++; dropThumbs(); if (canMark) { CSS.highlights.delete("chat-find"); CSS.highlights.delete("chat-find-now"); } };
  });
</script>

{#snippet limits()}
  {#if quota}
    <div class="limits" title={planTitle}>
      {#each quota.items as l (l.id)}
        <div class={["limit", { hot: !l.expired && l.used >= 85, old: l.expired }]} title={limitTip(l)}>
          <span>{limitName(l.id)}</span>
          <span class="meter"><i style:width={(l.expired ? 0 : Math.min(100, l.used)) + "%"}></i></span>
          <span class="num">{l.expired ? "—" : Math.round(l.used) + "%"}</span>
        </div>
      {/each}
    </div>
  {/if}
{/snippet}

{#snippet context()}
  {#if ctx != null}
    <div class="ctx" role="img" aria-label={t("Зайнято контексту: {n} %", { n: Math.round(ctx) })}
         title={t("Зайнято контексту: {a} з {b} токенів", { a: num(view?.info.context_tokens ?? 0), b: num(view?.info.context_window ?? 0) }) + (ctx > 80 ? ". " + t("Коли контекст заповниться, розмова стиснеться: раніше сказане лишиться в переказі.") : "")}>
      <Ring value={ctx} size={34} thick={4} color={ctx > 80 ? "var(--warn)" : "var(--accent)"}><b class="num">{Math.round(ctx)}</b></Ring>
    </div>
  {/if}
{/snippet}

{#snippet newChat()}
  <button class="chat new" disabled={!info || info.chats.length >= info.max} title={t("Нова розмова")} onclick={() => { adding = true; sheet = ""; form.cwd = info?.default_cwd ?? ""; }}><span class="plus">＋</span><span class="name">{t("Нова розмова")}</span></button>
{/snippet}

{#snippet chatRow(c: ChatMeta)}
  <button class={["chat", { on: c.id === active }]} title={c.title} onclick={() => { adding = false; sheet = ""; wanted = null; active = c.id; }}>
    <span class={["dot", { busy: c.busy, wait: c.waiting > 0, unread: c.unread && c.id !== active }]}></span>
    <span class="name">{c.title}</span>
    {#if c.waiting}<span class="badge num" title={t("чекає вашого дозволу")}>{c.waiting}</span>{/if}
  </button>
{/snippet}

{#snippet lookup()}
  <input class="look" type="search" bind:value={look} placeholder={t("Пошук у розмовах")} aria-label={t("Пошук у розмовах")} spellcheck="false" autocomplete="off"
         onkeydown={(e) => { if (e.key === "Escape" && look) { e.stopPropagation(); look = ""; } }} />
{/snippet}

{#snippet results()}
  <div class="found" aria-live="polite">
    {#each found ?? [] as f (f.chat)}
      <button class="chat" title={f.title} onclick={() => goTo(f.chat)}><span class="name"><b>{f.title}</b></span></button>
      {#each f.hits as h (h.seq)}
        <button class="piece" onclick={() => goTo(f.chat, h.match, h.seq)}><span class="muted">{h.who === "user" ? t("Ви") : t("Агент")} · {new Date(h.t * 1000).toLocaleDateString(locale(), { day: "numeric", month: "short" })}</span><span>{h.before}<mark>{h.match}</mark>{h.after}</span></button>
      {/each}
      {#if f.more}<p class="muted">{t("і ще збігів: {n}", { n: f.more })}</p>{/if}
    {:else}
      <p class="muted">{t("Нічого не знайдено. Шукаю у ваших словах і відповідях агента в усіх відкритих розмовах.")}</p>
    {/each}
  </div>
{/snippet}

{#snippet titleBox()}
  <input class="title" {@attach grab} bind:value={newTitle} maxlength="60" spellcheck="false" aria-label={t("Назва розмови")}
         onblur={rename} onkeydown={(e) => { if (e.key === "Enter") rename(); else if (e.key === "Escape") renaming = false; }} />
{/snippet}

{#snippet toolCard(b: Extract<Block, { kind: "tool" }>)}
  <div data-seq={b.ev.seq} class={["tool", { waiting: isWaiting(b), bad: b.result && !b.result.ok, sub: isAgent(b) }]}>
    <button class="thead" onclick={() => (open[tid(b)] = !open[tid(b)])} aria-expanded={!!open[tid(b)]}>
      <span class="mark">{#if isWaiting(b)}?{:else if !b.result}<i class="spin"></i>{:else if b.result.ok}✓{:else}!{/if}</span>
      {#if isAgent(b)}
        <b>{t("Субагент")}{agentKind(b.ev) ? " · " + agentKind(b.ev) : ""}</b>
        <span class="muted line plain selectable">{agentLine(b.ev)}</span>
        <span class="muted num">{[!b.result ? (busy ? t("працює") : t("перервано")) : b.result.ok ? t("готово") : t("помилка"), b.children.length ? t("кроків: {n}", { n: b.children.filter((c) => c.kind === "tool").length }) : ""].filter(Boolean).join(" · ")}</span>
      {:else if b.ev.name === "ExitPlanMode"}
        <b>{t("План агента")}</b>
        <span class="muted line plain">{isWaiting(b) ? t("чекає вашого рішення") : b.answer?.allow ? t("затверджено") : b.answer && b.answer.by !== "mozok" ? t("повернено на доопрацювання") : t("без відповіді")}</span>
      {:else if b.ev.name === "AskUserQuestion"}
        <b>{t("Питання агента")}</b>
        <span class="muted line plain selectable">{questionsOf(b.ev.input)[0]?.question ?? ""}</span>
      {:else}
        <b>{toolName(b.ev.name)}</b>
        <span class="muted line selectable">{toolLine(b.ev)}</span>
        {#if b.auto}<span class="muted rule" title={b.auto.temp ? t("Дозволено без запиту: для цього інструмента в розмові діє тимчасовий дозвіл.") : t("Дозволено без запиту: для цього інструмента в розмові є правило «завжди дозволяти».")}>{b.auto.temp ? t("за тимчасовим дозволом") : t("за правилом")}</span>{/if}
        {#if b.children.length}<span class="muted num">{t("кроків: {n}", { n: b.children.filter((c) => c.kind === "tool").length })}</span>{/if}
      {/if}
    </button>
    {#if b.ask?.plan}
      <div class="askbox">
        {#if b.ask.plan_text}
          <div class={["plan", "selectable", { folded: !isWaiting(b) && !open[tid(b)] }]}>{@html md(b.ask.plan_text)}</div>
          {#if b.ask.plan_cut}<span class="muted">{t("План задовгий: показано початок. Повний текст — у файлі плану, який назвав агент.")}</span>{/if}
        {:else}<span class="muted">{t("Агент просить вийти з режиму плану, але тексту плану не подав.")}</span>{/if}
        {#if isWaiting(b)}
          {#if canAct}
            <textarea class="qown" rows="2" maxlength="2000" placeholder={t("Зауваження до плану (якщо повертаєте на доопрацювання)")} bind:value={remarks[b.ask.req ?? ""]}></textarea>
            <div class="row">
              <span title={t("Агент вийде з режиму плану й почне роботу. Про кожну правку файла чи команду він далі питатиме дозволу.")}>
                <Button kind="accent" disabled={qSent[b.ask.req ?? ""]} onclick={() => planSend(b, true)}>{(remarks[b.ask.req ?? ""] ?? "").trim() ? t("Затвердити із зауваженнями") : t("Затвердити план")}</Button></span>
              <span title={t("Агент лишиться в режимі плану, отримає ваші зауваження й подасть план знову.")}>
                <Button disabled={qSent[b.ask.req ?? ""]} onclick={() => planSend(b, false)}>{t("Доопрацювати")}</Button></span>
            </div>
          {:else}<span class="muted">{t("Відповісти може лише пристрій із правом на дії.")}</span>{/if}
        {:else if b.answer && !b.answer.allow}
          <span class="muted selectable">{b.answer.by === "mozok" ? (b.answer.message ?? t("Без відповіді.")) : t("Ви повернули план на доопрацювання.")}</span>
        {/if}
      </div>
    {:else if isWaiting(b) && b.ask?.question}
      <div class="askbox" transition:slide={{ duration: prefs.motion ? 160 : 0 }}>
        {#each questionsOf(b.ask.input) as q, k (k)}
          <div class="q">
            <span class="qh">{#if q.header}<i class="chip">{q.header}</i>{/if}<b class="selectable">{q.question}</b>{#if q.multiSelect}<small class="muted">{t("можна кілька")}</small>{/if}</span>
            <div class="qopts">
              {#each q.options as o, n (n)}
                <button class={["qopt", { on: (picks[qk(b, k)] ?? []).includes(o.label) }]} disabled={!canAct || qSent[b.ask.req ?? ""]} onclick={() => qPick(b, k, q, o.label)}>
                  <b>{o.label}</b>{#if o.description && o.description !== o.label}<small class="muted">{o.description}</small>{/if}
                </button>
              {/each}
            </div>
            {#if canAct}
              <input class="qown" placeholder={t("Свій варіант")} spellcheck="false" maxlength="2000" value={own[qk(b, k)] ?? ""}
                     oninput={(e) => { own[qk(b, k)] = e.currentTarget.value; if (!q.multiSelect && e.currentTarget.value.trim()) picks[qk(b, k)] = []; }}
                     onkeydown={(e) => { if (e.key === "Enter" && !e.isComposing) { e.preventDefault(); qSend(b); } }} />
            {/if}
          </div>
        {/each}
        {#if canAct}
          <div class="row">
            <Button kind="accent" disabled={!qReady(b) || qSent[b.ask.req ?? ""]} onclick={() => qSend(b)}>{t("Відповісти")}</Button>
            <span title={t("Агент дізнається, що ви не відповіли, і вирішить сам або спитає інакше.")}><Button kind="ghost" disabled={qSent[b.ask.req ?? ""]} onclick={() => qSend(b, true)}>{t("Пропустити")}</Button></span>
          </div>
        {:else}<span class="muted">{t("Відповісти може лише пристрій із правом на дії.")}</span>{/if}
      </div>
    {:else if b.ask?.question && b.answer}
      <div class="qdone">
        {#if b.answer.allow && b.answer.answers}
          {#each Object.entries(b.answer.answers) as [q, a] (q)}<div><span class="muted selectable">{q}</span> <b class="selectable">{a}</b></div>{/each}
        {:else}<span class="muted">{b.answer.by === "mozok" ? (b.answer.message ?? t("Без відповіді.")) : t("Ви пропустили питання.")}</span>{/if}
      </div>
    {:else if isWaiting(b)}
      <div class="askbox" transition:slide={{ duration: prefs.motion ? 160 : 0 }}>
        <span>{t("Агент просить дозволу на цю дію.")}</span>
        {#if diffOf(b)}<Diff diff={diffOf(b)!} limit={40} />{/if}
        {#if !diffOf(b) || rawToo(b)}<pre class="selectable">{pretty(b.ask?.input)}</pre>{/if}
        {#if canAct}
          <div class="row">
            <Button kind="accent" onclick={() => post({ answer: { req: b.ask?.req, allow: true } })}>{t("Дозволити")}</Button>
            <Button onclick={() => post({ answer: { req: b.ask?.req, allow: false } })}>{t("Відмовити")}</Button>
            {#if b.ask?.name && !b.ask.once}
              <span title={t("Дозволити зараз і більше не питати про цей інструмент у цій розмові. Правило можна зняти в шапці розмови. У розмові доручення дозвіл діє й у наступних його запусках, якщо так вибрано в «Налаштуваннях» → «Безпека».")}>
                <Button kind="ghost" onclick={() => post({ answer: { req: b.ask?.req, allow: true, always: true } })}>{t("Завжди дозволяти {tool}", { tool: toolName(b.ask.name) })}</Button>
              </span>
              <span title={t("Дозволити зараз і годину не питати про цей інструмент у цій розмові. Потім агент знову питатиме.")}>
                <Button kind="ghost" onclick={() => post({ answer: { req: b.ask?.req, allow: true, minutes: 60 } })}>{t("На годину")}</Button>
              </span>
            {/if}
          </div>
        {:else}<span class="muted">{t("Відповісти може лише пристрій із правом на дії.")}</span>{/if}
      </div>
    {:else if b.answer && !b.answer.allow}
      <div class="denied muted">{b.answer.by === "mozok" ? (b.answer.message ?? t("Відмовлено.")) : t("Ви відмовили.")}</div>
    {/if}
    {#if diffOf(b) && !isWaiting(b)}
      <div class="dbox"><Diff diff={diffOf(b)!} limit={open[tid(b)] ? 60 : 8} /></div>
    {/if}
    {#if !open[tid(b)] && b.result && !isAgent(b) && !b.ask?.plan && (b.result.text ?? "").trim() && (!diffOf(b) || !b.result.ok)}
      <pre class={["peek", "muted", { bad: !b.result.ok }]}>{peek(b.result.text)}</pre>
    {/if}
    {#if open[tid(b)]}
      <div class="tbody" transition:slide={{ duration: prefs.motion ? 160 : 0 }}>
        {#if (!diffOf(b) || rawToo(b)) && !b.ask?.plan}<pre class="selectable">{pretty(b.ev.input)}</pre>{/if}
        {#each b.children as c (c.seq)}
          <div class="child muted">{#if c.kind === "tool"}<b>{toolName(c.name)}</b> {toolLine(c)}{:else}{(c.text ?? "").slice(0, 400)}{/if}</div>
        {/each}
        {#if b.result && !b.ask?.plan}
          <pre class={["selectable", "res", { bad: !b.result.ok }]}>{b.result.text || t("(без виводу)")}{b.result.more ? "\n" + t("…і ще {n} символів", { n: num(b.result.more) }) : ""}</pre>
        {/if}
      </div>
    {/if}
  </div>
{/snippet}

{#if info === null}
  <p class="muted empty">{core.online ? t("Завантажую…") : t("Ядро не відповідає")}</p>
{:else if !usable}
  <article class="card glass-2 rise none">
    <h3>{t("Агента ще не встановлено")}</h3>
    <p class="muted">{t("Тут можна розмовляти з агентом про дім. Він працює через Claude Code або Codex: котрийсь із них треба встановити на цьому комп'ютері й увійти у свій обліковий запис.")}</p>
    {#if onsetup}<Button kind="accent" onclick={onsetup}>{t("Відкрити майстер")}</Button>{/if}
  </article>
{:else}
  <div class={["shell", { slim, lone: !!lock }]}>
    {#if !lock && !phone.current}<aside class="glass-2 rise">
      <button class="chat fold" onclick={() => (slim = !slim)} title={slim ? t("Показати список розмов") : t("Згорнути список розмов")} aria-expanded={!slim}>
        <span class={["arrow", { back: !slim }]}>›</span><span class="name muted">{t("Розмови")}</span>
      </button>
      {#if !slim}{@render lookup()}{/if}
      {#if found && !slim}{@render results()}{:else}
        {#each info.chats as c (c.id)}
          {@render chatRow(c)}
        {/each}
        {#if canAct}
          {@render newChat()}
        {/if}
      {/if}
    </aside>{/if}

    <section class="glass-2 rise" style:--i={1}>
      {#if adding}
        <div class="newform">
          <h3>{t("Нова розмова")}</h3>
          <label><span class="muted">{t("Назва")}</span><input bind:value={form.title} placeholder={t("необов'язково")} spellcheck="false" /></label>
          <label><span class="muted">{t("Робоча тека")}</span><input bind:value={form.cwd} spellcheck="false" /></label>
          {#if form.cwd.trim() && !samePath(form.cwd, info.default_cwd)}
            <p class="hint">{t("Увага: правила й хуки, які посилаються на теку проєкту ({v}), працюють лише з робочою текою {dir}. В іншій теці вони можуть блокувати дії агента або не спрацювати.", { v: "$" + "{CLAUDE_PROJECT_DIR}", dir: info.default_cwd })}</p>
          {/if}
          {#if info.codex?.available}
            <label><span class="muted">{t("Агент")}</span>
              <select value={fresh} onchange={(e) => { form.provider = e.currentTarget.value; form.model = form.effort = form.role = ""; }}>
                {#if info.available}<option value="claude">Claude Code</option>{/if}<option value="codex">Codex</option></select></label>
          {/if}
          {#if info.roles?.length && fresh !== "codex"}
            <label><span class="muted">{t("Роль")}</span>
              <select bind:value={form.role} onchange={() => { if (!modesOf(form.role).includes(form.mode)) form.mode = "manual"; }}><option value="">{t("звичайний агент")}</option>{#each info.roles as r (r.id)}<option value={r.id}>{r.title}</option>{/each}</select></label>
            {#if form.role}<p class="muted">{roleOf(form.role)?.note ?? ""} {t("Змінити роль потім не можна: відкрийте нову розмову.")}</p>{/if}
          {/if}
          <label><span class="muted">{t("Модель")}</span>
            <select bind:value={form.model} onchange={() => { if (!offer(fresh, form.model).efforts.includes(form.effort)) form.effort = ""; }}><option value="">{t("типова")}</option>{#each offer(fresh, form.model).models as m (m.id)}<option value={m.id}>{m.title}</option>{/each}</select></label>
          <label><span class="muted">{t("Зусилля")}</span>
            <select bind:value={form.effort}><option value="">{t("типове")}</option>{#each offer(fresh, form.model).efforts as e (e)}<option value={e}>{effortName(e)}</option>{/each}</select></label>
          <label><span class="muted">{t("Режим дозволів")}</span>
            <select bind:value={form.mode}>{#each modesOf(form.role) as m (m)}<option value={m}>{modeName(m, fresh)}</option>{/each}</select></label>
          {#if form.role !== "network"}<label class="check" title={t("Разом із першим повідомленням агент отримає коротку довідку: що зараз не так, які оновлення чекають, що сталося за добу. Її текст буде видно у стрічці.")}>
            <input type="checkbox" bind:checked={form.snapshot} /> <span>{t("Дати агентові знімок стану дому на початку")}</span></label>{/if}
          <div class="row"><Button kind="accent" onclick={create}>{t("Почати")}</Button><Button kind="ghost" onclick={() => (adding = false)}>{t("Скасувати")}</Button></div>
          {#if fresh === "codex" && info.codex?.problem}<p class="hint" role="status">{info.codex.problem}</p>{/if}
          <p class="muted">{form.role ? t("Агент працює через Claude Code під вашою підпискою; із серверів MCP має лише Mozok. Інструкції робочої теки (CLAUDE.md, пам'ять) він бачить.") : t("Агент працює через {cli} під вашою підпискою; правила й сервери MCP — ті самі, що в його терміналі.", { cli: cli(fresh) })}</p>
        </div>
      {:else if !current}
        <div class="hello">
          <h3>{t("Розмов ще немає")}</h3>
          <p class="muted">{t("Тут агент працює у власному вікні Mozok: відповіді, дії та запити дозволів — картками, без термінала.")}</p>
          {#if canAct}<Button kind="accent" onclick={() => { adding = true; form.cwd = info?.default_cwd ?? ""; }}>{t("Нова розмова")}</Button>{/if}
        </div>
      {:else}
        {#if phone.current && !lock}
        <header class="slimhead">
          {#if renaming}<div class="it">{@render titleBox()}</div>
          {:else}
            <button class="pick" onclick={() => (sheet = "list")} aria-haspopup="dialog" aria-label={t("Розмови") + ": " + current.title + (others.wait ? ". " + t("Інші розмови чекають вашого дозволу: {n}", { n: others.wait }) : others.news ? ". " + t("Є нове в інших розмовах") : "")}>
              <h3>{current.title}</h3><span class="arrow down">›</span>
              {#if others.wait}<span class="badge num">{others.wait}</span>{:else if others.news}<span class="dot unread"></span>{/if}
            </button>
          {/if}
          {#if ctx != null}<button class="ring" onclick={() => (sheet = "options")} aria-haspopup="dialog" aria-label={t("Зайнято контексту: {n} %", { n: Math.round(ctx) })}>{@render context()}</button>{/if}
          <button class="icon big" onclick={() => (sheet = "options")} aria-haspopup="dialog" aria-label={t("Параметри розмови") + (alarm ? ". " + t("Ліміт підписки близько або дані про нього несвіжі") : "")} title={t("Параметри розмови")}>⋯{#if alarm}<i class="alarm"></i>{/if}</button>
        </header>
        {:else}
        <header>
          <div class="it">
            {#if renaming}
              {@render titleBox()}
            {:else if canAct}
              <button class="h3" title={t("Перейменувати розмову")} onclick={() => { newTitle = current.title; renaming = true; }}><h3>{current.title}</h3><i>✎</i></button>
            {:else}
              <h3>{current.title}</h3>
            {/if}
            <span class="muted selectable" title={roleOf(current.role)?.note}>{isCodex ? "Codex · " : ""}{current.role ? t("роль: {r}", { r: roleOf(current.role)?.title ?? t("невідома") }) + " · " : ""}{current.cwd}{view?.info.model ? " · " + view.info.model : ""}</span>
          </div>
          <button class={["icon", { on: finding }]} title={t("Пошук у розмові (Ctrl+F)")} aria-label={t("Пошук у розмові (Ctrl+F)")} onclick={() => find(!finding)}>⌕</button>
          {#if !lock}<button class="icon" disabled={exporting || !events.length} title={t("Зберегти розмову як Markdown; паролі й ключі буде приховано")} aria-label={t("Експорт розмови")} onclick={exportChat}>⇩</button>{/if}
          {@render context()}
          {#if canAct && !lock}
            <button class={["icon", { on: budgetOpen || !!budgetText(current.budget) }]} title={budgetText(current.budget) ? t("Бюджет ходу: {b}", { b: budgetText(current.budget) }) : t("Бюджет ходу: межі часу, кроків і ліміту підписки")}
                    aria-label={t("Бюджет ходу")} aria-expanded={budgetOpen} onclick={openBudget}>◔</button>
            <select class="opt" value={current.model} disabled={busy} aria-label={t("Модель")} onchange={(e) => pickModel(e.currentTarget.value)}>
              <option value="">{t("типова модель")}</option>{#each offer(current.provider, current.model).models as m (m.id)}<option value={m.id}>{m.title}</option>{/each}
            </select>
            <select class="opt" value={current.effort} disabled={busy} aria-label={t("Зусилля")} onchange={(e) => post({ options: { effort: e.currentTarget.value } })}>
              <option value="">{t("типове зусилля")}</option>{#each offer(current.provider, current.model).efforts as e (e)}<option value={e}>{effortName(e)}</option>{/each}
            </select>
            <select class="opt" value={current.mode || "manual"} disabled={busy} aria-label={t("Режим дозволів")} onchange={(e) => post({ options: { mode: e.currentTarget.value } })}>
              {#each modesOf(current.role) as m (m)}<option value={m}>{modeName(m, current.provider)}</option>{/each}
            </select>
            <Button kind="ghost" onclick={() => close(current)}>{t("Закрити")}</Button>
          {/if}
        </header>
        {/if}
        {#if finding}
          <div class="find" transition:slide={{ duration: prefs.motion ? 140 : 0 }}>
            <input bind:this={findBox} bind:value={q} placeholder={t("Шукати в розмові")} spellcheck="false"
                   onkeydown={(e) => { if (e.key === "Enter") { e.preventDefault(); step(e.shiftKey ? -1 : 1); } else if (e.key === "Escape") find(false); }} />
            <span class="muted num">{q.trim() ? (hits ? t("{a} з {b}", { a: hit + 1, b: hits }) : t("немає збігів")) : ""}</span>
            <button class="icon" disabled={!hits} onclick={() => step(-1)} aria-label={t("Попередній збіг")}>↑</button>
            <button class="icon" disabled={!hits} onclick={() => step(1)} aria-label={t("Наступний збіг")}>↓</button>
            <button class="icon" onclick={() => find(false)} aria-label={t("Закрити пошук")}>×</button>
          </div>
        {/if}
        {#if budgetOpen && canAct}
          <div class="rules budget" transition:slide={{ duration: prefs.motion ? 140 : 0 }}>
            <span class="muted" title={t("Перевищив межу — хід м'яко зупиняється, а у «Вхідних» з'являється запис. Порожнє поле — без межі. Діє одразу, і на хід, що вже триває. Час, поки агент чекає на вашу відповідь, не рахується; кроки субагентів рахуються.")}>{t("Зупиняти хід, якщо:")}</span>
            <label>{t("триває довше")} <input type="number" min="0" max={info.budget_max?.minutes} step="1" bind:value={bud.minutes} placeholder="—" /> {t("хв")}</label>
            <label>{t("кроків більше")} <input type="number" min="0" max={info.budget_max?.steps} step="1" bind:value={bud.steps} placeholder="—" /></label>
            <label title={planTitle}>{t("ліміт підписки понад")} <input type="number" min="0" max="100" step="1" bind:value={bud.limit} placeholder="—" /> %</label>
            <Button kind="accent" disabled={budBad} onclick={() => saveBudget()}>{t("Зберегти")}</Button>
            {#if budgetText(current.budget)}<Button kind="ghost" onclick={() => saveBudget(true)}>{t("Зняти бюджет")}</Button>{/if}
            {#if phone.current && !lock}<button class="icon shut" onclick={() => (budgetOpen = false)} aria-label={t("Закрити")}>×</button>{/if}
          </div>
        {/if}
        {#if quota || current.allow?.length || temps.length || running || current.files_bytes || budgetText(current.budget)}
          {#if !phone.current || lock}
          <div class="strip">
            {#if running}<span class="chip live"><i></i>{t("субагентів працює: {n}", { n: running })}</span>{/if}
            {#if current.allow?.length || temps.length}
              <button class={["chip", { on: rulesOpen }]} onclick={() => (rulesOpen = !rulesOpen)} aria-expanded={rulesOpen}
                      title={t("Інструменти, які агент у цій розмові викликає без запиту дозволу")}>{current.allow?.length ? t("завжди дозволено: {n}", { n: current.allow.length }) : ""}{current.allow?.length && temps.length ? " · " : ""}{temps.length ? t("тимчасово: {n}", { n: temps.length }) : ""}</button>
            {/if}
            {#if budgetText(current.budget)}<button class={["chip", { on: budgetOpen }]} onclick={openBudget} disabled={!canAct} title={t("Бюджет ходу: перевищив межу — хід зупиняється")}>{t("бюджет: {b}", { b: budgetText(current.budget) })}</button>{/if}
            {#if current.budget_blind}<span class="chip warnchip" title={staleLimits}>{t("дані про ліміт несвіжі")}</span>{/if}
            {#if current.files_bytes}<span class="chip" title={t("Вкладення цієї розмови на диску; стеля — {n}", { n: sizeOf(info.max_chat_bytes ?? 0) })}>{t("вкладення: {n}", { n: sizeOf(current.files_bytes) })}</span>{/if}
            {@render limits()}
          </div>
          {/if}
          {#if rulesOpen && (current.allow?.length || temps.length)}
            <div class="rules" transition:slide={{ duration: prefs.motion ? 140 : 0 }}>
              <span class="muted">{t("Без запиту в цій розмові:")}</span>
              {#if phone.current && !lock}<button class="icon shut" onclick={() => (rulesOpen = false)} aria-label={t("Закрити")}>×</button>{/if}
              {#each temps as [tool, until] (tool)}
                <span class="chip" title={t("Тимчасовий дозвіл: після цього часу агент знову питатиме")}>{toolName(tool)} · {t("до {t}", { t: hhmm(until) })}{#if canAct}<button onclick={() => post({ forget: tool })} aria-label={t("Зняти правило для {tool}", { tool: toolName(tool) })} title={t("Зняти правило: агент знову питатиме дозволу")}>×</button>{/if}</span>
              {/each}
              {#each current.allow ?? [] as tool (tool)}
                <span class="chip">{toolName(tool)}{#if canAct}<button onclick={() => post({ forget: tool })} aria-label={t("Зняти правило для {tool}", { tool: toolName(tool) })} title={t("Зняти правило: агент знову питатиме дозволу")}>×</button>{/if}</span>
              {/each}
            </div>
          {/if}
        {/if}

        <!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions -->
        <div class="feed" bind:this={feed} onscroll={scrolled} onclick={clicked}>
          {#if !events.length && view}
            <p class="muted start">{touch.current ? t("Напишіть агентові, що зробити. «/» — команди й навички, «@» — сутність або файл.") : t("Напишіть агентові, що зробити. Enter — надіслати, Shift+Enter — новий рядок, «/» — команди й навички.")}</p>
          {/if}
          {#each blocks as b (b.ev.seq)}
            {#if b.kind === "user"}
              <!-- Довідка від ядра (AH-212) — окреме поле події, не слова людини; текст — дослівно те, що отримав агент. -->
              {#if b.ev.context}<details class="snap"><summary class="muted">{t("Агент отримав довідку від Mozok")}</summary><pre class="selectable">{b.ev.context}</pre></details>{/if}
              <div class="msg user" data-seq={b.ev.seq}>
                {#if b.ev.files?.length}
                  <div class="files">
                    {#each b.ev.files as f (f.path)}
                      {#if f.thumb && f.file}
                        <button class="shot" title={f.name + " · " + sizeOf(f.bytes)} onclick={(e) => (zoom = (e.currentTarget.firstElementChild as HTMLImageElement).src || null)}><img {@attach (node: HTMLImageElement) => thumb(node, f.file ?? "")} alt={f.name} /></button>
                      {:else}
                        <span class="file" title={f.path}><i>{f.image ? "▣" : "▤"}</i>{f.name}<small class="muted num">{sizeOf(f.bytes)}</small></span>
                      {/if}
                    {/each}
                  </div>
                {/if}
                {#if b.ev.text}<div class={["bubble", "selectable", { pend: b.state === "queued" && busy }]}>{b.ev.text}</div>{/if}<span class="meta muted num">{#if b.state === "queued" && busy}<span title={t("Агент побачить повідомлення, щойно закінчить поточний крок.")}>{t("у черзі")} · </span>{:else if b.state === "lost"}<span class="lost" title={t("Хід перервано раніше, ніж агент дійшов до цього повідомлення. Надішліть його ще раз.")}>{t("агент не побачив")} · </span>{/if}{b.ev.by && b.ev.by !== "ui" ? b.ev.by.replace(/^web:/, "") + " · " : ""}{hhmm(b.ev.t)}</span>
                {#if !lock}
                  <span class="acts">
                    <button disabled={busy} title={busy ? t("Дочекайтесь кінця ходу або зупиніть його") : t("Повернути файли до стану перед цим повідомленням. Команди оболонки й дії в домі не скасовуються.")} onclick={() => undoFrom(b.ev.seq)}>{t("Скасувати правки відтоді")}</button>
                    <button title={t("Нова розмова, що починається з переказу цієї до цього повідомлення")} onclick={() => branchFrom(b.ev.seq)}>{t("Гілка звідси")}</button>
                  </span>
                {/if}</div>
            {:else if b.kind === "text"}
              <!-- eslint-disable-next-line svelte/no-at-html-tags -->
              <div class="msg agent selectable" data-seq={b.ev.seq}>{@html md(b.ev.text ?? "")}</div>
            {:else if b.kind === "thought"}
              {#if b.ev.text}
                <details class="thought muted"><summary>{b.ev.ms ? t("Думав {n}", { n: took(b.ev.ms) }) : t("Думав")}</summary><div class="selectable">{b.ev.text}</div></details>
              {:else}
                <div class="thought muted num">{b.ev.ms ? t("Думав {n}", { n: took(b.ev.ms) }) : t("Думав")}</div>
              {/if}
            {:else if b.kind === "tool"}
              {@render toolCard(b)}
            {:else if b.kind === "result"}
              <div class={["turn", "muted", "num", { bad: !b.ev.ok }]}><span></span>{b.ev.budget ? t("зупинено за бюджетом") + ": " + budgetWhy(b.ev.budget) : b.ev.stopped ? t("зупинено") : b.ev.ok ? t("готово") : t("хід завершився з помилкою")} · {took(b.ev.ms)}{b.ev.out_tokens ? " · " + t("{n} токенів відповіді", { n: num(b.ev.out_tokens) }) : ""} · {hhmm(b.ev.t)}<span></span></div>
              {#if !b.ev.ok && b.ev.text}<div class="msg err selectable">{b.ev.text}</div>{/if}
            {:else if b.kind === "error"}
              <div class="msg err selectable" data-seq={b.ev.seq}>{b.ev.text}</div>
            {:else if b.kind === "undo"}
              <div class="compact" role="note">
                <b>{t("Правки файлів скасовано")}</b>
                <span class="muted">{t("Повернуто: {a}, прибрано створених: {b}, лишилось як є: {c}", { a: b.ev.restored?.length ?? 0, b: b.ev.deleted?.length ?? 0, c: b.ev.skipped?.length ?? 0 })}</span>
                <details class="undone"><summary class="muted">{t("Які файли")}</summary>
                  <ul class="selectable">
                    {#each b.ev.restored ?? [] as p (p)}<li>{t("повернуто")}: {p}</li>{/each}
                    {#each b.ev.deleted ?? [] as p (p)}<li>{t("прибрано")}: {p}</li>{/each}
                    {#each b.ev.skipped ?? [] as s (s.path)}<li>{t("лишилось")}: {s.path} — {s.reason}</li>{/each}
                  </ul>
                  {#if b.ev.kept}<p class="muted selectable">{t("Версії до скасування")}: {b.ev.kept}</p>{/if}
                </details>
              </div>
            {:else if b.kind === "branch"}
              <div class="compact" role="note">
                <b>{t("Гілка розмови «{title}»", { title: b.ev.title ?? "" })}</b>
                <span class="muted">{t("З першим повідомленням агент отримає переказ тієї розмови до місця відгалуження, а не повну її пам'ять.")}</span>
              </div>
            {:else if b.kind === "compact"}
              <div class="compact" role="note">
                <b>{b.ev.manual ? t("Розмову стиснуто на ваше прохання") : t("Розмову стиснуто: контекст заповнився")}</b>
                <span class="muted">{b.ev.tokens ? t("Було {n} токенів. Сказане вище агент далі пам'ятає лише в короткому переказі.", { n: num(b.ev.tokens) }) : t("Сказане вище агент далі пам'ятає лише в короткому переказі.")}</span>
              </div>
            {:else if b.kind === "snapshot"}
              <!-- Текст знімка — українською: це дослівно те, що отримав агент. -->
              <details class="snap"><summary class="muted">{t("Агент отримав знімок стану дому")}</summary><pre class="selectable">{b.ev.text}</pre></details>
            {:else}
              <div class="turn muted"><span></span>{b.ev.text}<span></span></div>
            {/if}
          {/each}
          {#if view?.partial}
            <!-- eslint-disable-next-line svelte/no-at-html-tags -->
            <div class="msg agent live selectable">{@html md(view.partial)}<i class="caret"></i></div>
          {/if}
        </div>
        {#if busy}
          <div class={["now", { ask: !!view?.pending.length }]} role="status">
            <span class="think"><i></i><i></i><i></i></span>
            <b>{phaseText}</b>
            {#if !view?.pending.length && secs(view?.phase?.since) >= 2}<span class="muted num">{span(secs(view?.phase?.since))}</span>{/if}
            {#if view?.phase?.what === "thinking" && view.phase.tokens}<span class="muted num">{t("≈{n} токенів роздумів", { n: num(view.phase.tokens) })}</span>{/if}
            {#if view?.pending.length}<button class="jump" onclick={() => feed?.querySelector(".tool.waiting")?.scrollIntoView({ block: "center", behavior: prefs.motion ? "smooth" : "instant" })}>{t("Показати запит")}</button>{/if}
            <span class="grow"></span>
            {#if running && phone.current && !lock}<span class="muted num">{t("субагентів працює: {n}", { n: running })}</span>{/if}
            {#if view?.turn_since}<span class="muted num whole">{t("хід триває {n}", { n: span(secs(view.turn_since)) })}</span>{/if}
          </div>
        {/if}

        {#if todos.length}
          <div class="todo">
            <button class="thead" onclick={() => (todoOpen = !todoOpen)} aria-expanded={todoOpen}>
              <b>{t("План агента")}</b>
              <span class="bar"><i style:width={(todoDone / todos.length) * 100 + "%"}></i></span>
              <span class="muted num">{t("{a} з {b}", { a: todoDone, b: todos.length })}</span>
              <span class={["arrow", { down: todoOpen }]}>›</span>
            </button>
            {#if todoOpen}
              <ul transition:slide={{ duration: prefs.motion ? 160 : 0 }}>
                {#each todos as x, i (i)}
                  <li class={x.status}><i>{x.status === "completed" ? "✓" : x.status === "in_progress" ? "▸" : "○"}</i><span>{x.status === "in_progress" && x.activeForm ? x.activeForm : x.content}</span></li>
                {/each}
              </ul>
            {/if}
          </div>
        {/if}
        {#if canAct}
          {#if atts.length}
            <div class="atts">
              {#each atts as a, i (a.name + i)}
                <span class="att">
                  {#if a.url}<img src={a.url} alt="" />{:else}<i>▤</i>{/if}
                  <span class="an">{a.name}</span><small class="muted num">{sizeOf(a.bytes)}</small>
                  <button onclick={() => dropAtt(i)} aria-label={t("Прибрати вкладення")}>×</button>
                </span>
              {/each}
            </div>
          {/if}
          <div class={["composer", { dragging }]} role="group" ondragover={(e) => { e.preventDefault(); dragging = true; }} ondragleave={() => (dragging = false)} ondrop={dropped}>
            <input type="file" multiple hidden bind:this={picker} onchange={(e) => { addFiles([...(e.currentTarget.files ?? [])]); e.currentTarget.value = ""; }} />
            <button class="clip" onclick={() => picker?.click()} title={t("Прикріпити файли")} aria-label={t("Прикріпити файли")}>＋</button>
            {#if mention}
              <div class="hints mentions glass-2" role="listbox" aria-label={t("Згадки")}>
                {#each mention.items as it, k (it.kind + it.id)}
                  <button role="option" aria-selected={k === mention.sel} class={{ on: k === mention.sel }} onmousedown={(e) => { e.preventDefault(); mentionPick(it); }} onmouseenter={() => { if (mention) mention.sel = k; }}>
                    <i class="chip">{mentionKind(it.kind)}</i><b>{it.id}</b>{#if it.kind !== "file" && it.name && it.name !== it.id}<span class="muted">{it.name}</span>{/if}{#if it.where}<span class="muted">· {it.where}</span>{/if}
                  </button>
                {/each}
              </div>
            {/if}
            {#if hints.length}
              <div class="hints glass-2">
                {#each hints as h (h)}<button onclick={() => { draft = "/" + h + " "; input?.focus(); }}>/{h}</button>{/each}
              </div>
            {/if}
            <textarea bind:this={input} bind:value={draft} rows="1" spellcheck="false" placeholder={phone.current ? (busy ? t("Дописати…") : t("Повідомлення…")) : busy ? t("Допишіть агентові — побачить після поточного кроку") : t("Повідомлення агентові — @ знайде сутність чи файл")}
                      onkeydown={key} oninput={() => { grow(); mentionScan(); }} onfocus={() => clearTimeout(mentionBlur)} onblur={() => { clearTimeout(mentionBlur); mentionBlur = setTimeout(mentionClose, 150); }}
                      onpaste={pasted} aria-autocomplete="list"></textarea>
            {#if !busy || draft.trim() || atts.length}
              {#if phone.current}
                <button class="go" disabled={sending || (!draft.trim() && !atts.length)} aria-busy={sending} title={busy ? t("У чергу") : t("Надіслати")} aria-label={busy ? t("У чергу") : t("Надіслати")} onclick={send}>↑</button>
              {:else}
                <Button kind="accent" busy={sending} disabled={!draft.trim() && !atts.length} onclick={send}>{busy ? t("У чергу") : t("Надіслати")}</Button>
              {/if}
            {/if}
            {#if busy}
              <span title={view?.phase?.what === "stopping" ? t("Агент уже зупиняється. Натисніть ще раз, щоб обірвати негайно.") : t("Перервати хід. Розмова лишається готовою до наступного повідомлення.")}>
                {#if phone.current}<button class="go stop" onclick={() => post({ interrupt: true })} aria-label={view?.phase?.what === "stopping" ? t("Обірвати") : t("Зупинити")}>{view?.phase?.what === "stopping" ? "×" : "■"}</button>
                {:else}<Button kind="danger" onclick={() => post({ interrupt: true })}>{view?.phase?.what === "stopping" ? t("Обірвати") : t("Зупинити")}</Button>{/if}
              </span>
            {/if}
          </div>
        {:else}
          <p class="muted ro">{t("Цей пристрій під'єднано лише для перегляду.")}</p>
        {/if}
      {/if}
    </section>
  </div>
{/if}

<svelte:window onkeydown={hotkey} onfocus={seenNow} />
{#if zoom}
  <!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions -->
  <div class="zoom" onclick={() => (zoom = null)}><img src={zoom} alt="" /></div>
{/if}

{#if exported}
  <Sheet title={t("Експорт розмови")} onclose={() => (exported = null)}>
    <div class="export">
      <p class="muted">{t("Повідомлень: {n}. Приховано місць, схожих на паролі й ключі: {h}. Вивід інструментів не включено. Імена, адреси й назви файлів лишаються. Перегляньте текст, перш ніж ділитися: автоматична перевірка може щось пропустити.", { n: exported.messages, h: exported.hidden })}</p>
      <textarea readonly value={exported.text} aria-label={t("Текст експорту")} spellcheck="false"></textarea>
      <div class="row"><Button kind="accent" onclick={saveExport}>{t("Зберегти файл")}</Button><Button onclick={() => copyText(exported!.text).then(() => toast(true, t("Скопійовано."))).catch(() => toast(false, t("Не вдалося скопіювати.")))}>{t("Копіювати")}</Button></div>
    </div>
  </Sheet>
{/if}
{#if sheet === "list" && info}
  <Sheet title={t("Розмови")} onclose={() => (sheet = "")}>
    <div class="list">
      {@render lookup()}
      {#if found}{@render results()}{:else}
        {#each info.chats as c (c.id)}{@render chatRow(c)}{/each}
        {#if canAct}{@render newChat()}{/if}
      {/if}
    </div>
  </Sheet>
{:else if sheet === "options" && current && info}
  <Sheet title={current.title} onclose={() => (sheet = "")}>
    <div class="list">
      <button class="chat" onclick={() => { sheet = ""; find(true); }}><span class="plus">⌕</span><span class="name">{t("Шукати в розмові")}</span></button>
      <button class="chat" disabled={exporting || !events.length} onclick={() => { sheet = ""; exportChat(); }}><span class="plus">⇩</span><span class="name">{t("Експорт розмови")}</span></button>
      {#if canAct}
        <button class="chat" onclick={() => { sheet = ""; newTitle = current.title; renaming = true; }}><span class="plus">✎</span><span class="name">{t("Перейменувати розмову")}</span></button>
        <button class="chat" onclick={() => { sheet = ""; if (!budgetOpen) openBudget(); }}><span class="plus">◔</span><span class="name">{t("Бюджет ходу")}</span><small class="num">{budgetText(current.budget) || t("без межі")}</small></button>
      {/if}
      {#if current.allow?.length || temps.length}
        <button class="chat" onclick={() => { sheet = ""; rulesOpen = true; }}><span class="plus">✓</span><span class="name">{t("Дозволено без запиту")}</span><small class="num">{(current.allow?.length ?? 0) + temps.length}</small></button>
      {/if}
    </div>
    {#if canAct}
      <div class="opts">
        <label><span>{t("Модель")}</span><select value={current.model} disabled={busy} onchange={(e) => pickModel(e.currentTarget.value)}>
          <option value="">{t("типова")}</option>{#each offer(current.provider, current.model).models as m (m.id)}<option value={m.id}>{m.title}</option>{/each}</select></label>
        <label><span>{t("Зусилля")}</span><select value={current.effort} disabled={busy} onchange={(e) => post({ options: { effort: e.currentTarget.value } })}>
          <option value="">{t("типове")}</option>{#each offer(current.provider, current.model).efforts as e (e)}<option value={e}>{effortName(e)}</option>{/each}</select></label>
        <label><span>{t("Режим дозволів")}</span><select value={current.mode || "manual"} disabled={busy} onchange={(e) => post({ options: { mode: e.currentTarget.value } })}>
          {#each modesOf(current.role) as m (m)}<option value={m}>{modeName(m, current.provider)}</option>{/each}</select></label>
        {#if busy}<p class="muted">{t("Модель, зусилля й режим можна змінити після завершення ходу.")}</p>{/if}
      </div>
    {/if}
    <div class="facts muted">
      {#if ctx != null}<span class={{ hotline: ctx > 80 }}>{t("Зайнято контексту: {n} %", { n: Math.round(ctx) })}. {ctx > 80 ? t("Коли контекст заповниться, розмова стиснеться: раніше сказане лишиться в переказі.") : ""}</span>{/if}
      {#if quota}
        <span>{isCodex ? t("Ліміти підписки ChatGPT") : t("Ліміти підписки Claude")}</span>{@render limits()}
        {#each quota.items as l (l.id)}{#if l.resets_at}<span>{limitName(l.id)}: {limitTip(l)}</span>{/if}{/each}
      {/if}
      {#if current.budget_blind}<span class="hotline">{t("дані про ліміт несвіжі")}. {staleLimits}</span>{/if}
      {#if current.files_bytes}<span>{t("Вкладення розмови: {n}", { n: sizeOf(current.files_bytes) })}</span>{/if}
      <span class="selectable">{t("Робоча тека")}: {current.cwd}</span>
      {#if view?.info.model}<span>{view.info.model}</span>{/if}
    </div>
    {#if canAct}<div class="list"><button class="chat bye" onclick={() => { sheet = ""; close(current); }}><span class="plus">×</span><span class="name">{t("Закрити розмову")}</span></button></div>{/if}
  </Sheet>
{/if}

{#if ask}
  <Dialog action={ask.def} onconfirm={() => ask?.run()} oncancel={() => (ask = null)} />
{/if}

<style>
  .empty { padding: var(--s6); text-align: center; }
  .card { border-radius: var(--r-m); padding: var(--s4); }
  .card.none { display: grid; gap: var(--s3); justify-items: start; }
  .card.none p { max-width: 640px; }
  .shell { display: grid; grid-template-columns: 220px minmax(0, 1fr); gap: var(--s4); flex: 1; min-height: 0; }
  .shell { transition: grid-template-columns 220ms var(--ease); }
  .shell.slim { grid-template-columns: 52px minmax(0, 1fr); }
  .shell.lone { grid-template-columns: minmax(0, 1fr); }
  .slim aside { padding: var(--s2) 6px; }
  .slim .chat { justify-content: center; padding: var(--s2) 0; }
  .slim .chat .name { display: none; }
  .slim .badge { position: absolute; transform: translate(10px, -9px); padding: 0 5px; }
  .chat.fold { font-size: var(--f-xs); }
  .arrow { display: inline-block; width: 12px; text-align: center; font-size: 15px; line-height: 1; transition: transform 220ms var(--ease); }
  .arrow.back { transform: rotate(180deg); }
  .plus { width: 12px; text-align: center; }
  .files { display: flex; flex-wrap: wrap; gap: 6px; justify-content: flex-end; }
  .file, .att { display: inline-flex; align-items: center; gap: 6px; padding: 4px 10px; border-radius: 10px; background: var(--hover); box-shadow: inset 0 0 0 1px var(--line); font-size: var(--f-xs); max-width: 280px; }
  .file i, .att i { font-style: normal; color: var(--accent); }
  .atts { display: flex; flex-wrap: wrap; gap: 6px; padding: var(--s2) var(--s4) 0; border-top: 1px solid var(--line); }
  .atts + .composer { border-top: 0; }
  .att img { width: 28px; height: 28px; object-fit: cover; border-radius: 6px; }
  .an { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .att button { border: 0; background: none; color: var(--muted); font-size: 15px; padding: 0 2px; line-height: 1; }
  .att button:hover { color: var(--crit); }
  .clip { flex: none; width: 36px; height: 36px; border-radius: 50%; border: 0; background: var(--hover); color: var(--muted); font-size: 18px; box-shadow: inset 0 0 0 1px var(--line); transition: background var(--t-fast), color var(--t-fast); }
  .clip:hover { color: var(--accent); background: var(--accent-soft); }
  .composer.dragging { box-shadow: inset 0 0 0 2px var(--accent); background: var(--accent-soft); }
  aside { border-radius: var(--r-m); padding: var(--s2); display: flex; flex-direction: column; gap: 2px; overflow-y: auto; }
  .chat { position: relative; display: flex; align-items: center; gap: var(--s2); padding: var(--s2) var(--s3); border: 0; border-radius: var(--r-s); background: none; text-align: left; color: var(--muted); transition: background var(--t-fast); }
  .chat:hover { background: var(--hover); }
  .chat.on { background: var(--accent-soft); color: var(--text); font-weight: 600; }
  .chat.new { color: var(--accent); margin-top: var(--s2); }
  .chat .name { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .dot { width: 7px; height: 7px; border-radius: 50%; background: var(--unknown); flex: none; }
  .dot.busy { background: var(--accent); animation: breathe 1.4s var(--ease) infinite; }
  .dot.unread { background: var(--ok); box-shadow: 0 0 0 3px color-mix(in oklch, var(--ok) 25%, transparent); }
  .dot.wait { background: var(--warn); animation: breathe 1.4s var(--ease) infinite; }
  .badge { background: var(--warn); color: #1b1300; border-radius: 999px; padding: 0 7px; font-size: 11px; font-weight: 700; }
  section { border-radius: var(--r-m); display: flex; flex-direction: column; min-width: 0; overflow: hidden; }
  header { display: flex; align-items: center; gap: var(--s3); padding: var(--s3) var(--s4); border-bottom: 1px solid var(--line); }
  .it { flex: 1 1 160px; min-width: 120px; display: grid; }
  header select { flex: 0 1 132px; min-width: 84px; }
  .it span { font-size: var(--f-xs); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  h3 { margin: 0; font-size: var(--f-m); font-weight: 600; }
  .ctx b { font-size: 10px; }
  .h3 { display: flex; align-items: center; gap: 6px; border: 0; background: none; padding: 0; color: inherit; text-align: left; min-width: 0; cursor: text; }
  .h3 h3 { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .h3 i { font-style: normal; font-size: 12px; color: var(--faint); opacity: 0; transition: opacity var(--t-fast); }
  .h3:hover i { opacity: 1; }
  .title { font-size: var(--f-m); font-weight: 600; padding: 2px 8px; margin: -3px 0 -3px -8px; max-width: 420px; }
  .icon { flex: none; width: 30px; height: 30px; border-radius: 50%; border: 0; background: none; color: var(--muted); font-size: 16px; line-height: 1; transition: background var(--t-fast), color var(--t-fast); }
  .icon:hover:not(:disabled), .icon.on { background: var(--hover); color: var(--text); }
  .icon:disabled { opacity: 0.4; }
  .find { display: flex; align-items: center; gap: var(--s2); padding: var(--s2) var(--s4); border-bottom: 1px solid var(--line); }
  .find input { flex: 1; min-width: 0; max-width: 360px; font-size: var(--f-s); }
  .find .muted { font-size: var(--f-xs); min-width: 64px; }
  :global(::highlight(chat-find)) { background-color: color-mix(in oklch, var(--warn) 38%, transparent); }
  :global(::highlight(chat-find-now)) { background-color: var(--warn); color: #1b1300; }
  .strip, .rules { display: flex; align-items: center; flex-wrap: wrap; gap: var(--s2) var(--s3); padding: 6px var(--s4); border-bottom: 1px solid var(--line); font-size: var(--f-xs); }
  .chip { display: inline-flex; align-items: center; gap: 6px; padding: 2px 10px; border-radius: 999px; border: 0; background: var(--hover); color: var(--muted); font-size: var(--f-xs); box-shadow: inset 0 0 0 1px var(--line); }
  button.chip:hover, .chip.on { color: var(--text); }
  .chip.live i { width: 6px; height: 6px; border-radius: 50%; background: var(--accent); animation: breathe 1.4s var(--ease) infinite; }
  .chip button { border: 0; background: none; color: var(--muted); padding: 0; font-size: 14px; line-height: 1; }
  .chip button:hover { color: var(--crit); }
  .limits { margin-left: auto; display: flex; gap: var(--s4); flex-wrap: wrap; }
  .limit { display: flex; align-items: center; gap: var(--s2); color: var(--muted); }
  .limit.old { opacity: 0.55; }
  .meter { width: 56px; height: 5px; border-radius: 999px; background: var(--hover); overflow: hidden; box-shadow: inset 0 0 0 1px var(--line); }
  .meter i { display: block; height: 100%; border-radius: 999px; background: var(--accent); transition: width var(--t-fast) var(--ease); }
  .hot .meter i { background: var(--warn); }
  .rule { font-size: 11px; white-space: nowrap; }
  .tool.sub { background: color-mix(in oklch, var(--accent) 7%, var(--hover)); box-shadow: inset 2px 0 0 var(--accent), inset 0 0 0 1px var(--line); }
  .line.plain { font-family: inherit; }
  .shot { border: 0; padding: 0; background: var(--hover); border-radius: 12px; overflow: hidden; box-shadow: inset 0 0 0 1px var(--line); min-width: 56px; min-height: 56px; cursor: zoom-in; }
  .shot img { display: block; max-width: 220px; max-height: 160px; object-fit: cover; }
  .zoom { position: fixed; inset: 0; z-index: 50; display: grid; place-items: center; background: rgb(0 0 0 / 0.72); cursor: zoom-out; padding: var(--s5); }
  .zoom img { max-width: 100%; max-height: 100%; border-radius: var(--r-s); box-shadow: 0 20px 60px rgb(0 0 0 / 0.5); }
  .todo { border-top: 1px solid var(--line); }
  .todo .thead { padding: 6px var(--s4); }
  .todo .bar { flex: 1; max-width: 160px; height: 5px; border-radius: 999px; background: var(--hover); overflow: hidden; box-shadow: inset 0 0 0 1px var(--line); }
  .todo .bar i { display: block; height: 100%; background: var(--ok); border-radius: 999px; transition: width 260ms var(--ease); }
  .todo .arrow.down { transform: rotate(90deg); }
  .todo ul { list-style: none; margin: 0; padding: 0 var(--s4) var(--s2); display: grid; gap: 2px; max-height: 180px; overflow-y: auto; font-size: var(--f-s); }
  .todo li { display: flex; gap: var(--s2); align-items: baseline; color: var(--muted); }
  .todo li i { font-style: normal; width: 14px; text-align: center; flex: none; }
  .todo li.completed { color: var(--faint); text-decoration: line-through; }
  .todo li.completed i { color: var(--ok); text-decoration: none; }
  .todo li.in_progress { color: var(--text); font-weight: 600; }
  .todo li.in_progress i { color: var(--accent); }
  .hint { margin: 0; padding: var(--s2) var(--s3); border-radius: var(--r-s); font-size: var(--f-xs); background: color-mix(in oklch, var(--warn) 14%, transparent); box-shadow: inset 2px 0 0 var(--warn); }
  :is(.msg.agent, .plan) :global(.code) { position: relative; margin: var(--s2) 0; }
  :is(.msg.agent, .plan) :global(.code pre) { margin: 0; }
  :is(.msg.agent, .plan) :global(.code .copy) { position: absolute; top: 6px; right: 6px; border: 0; border-radius: 8px; padding: 2px 9px; font-size: 11px; background: rgb(var(--surface)); color: var(--muted); box-shadow: inset 0 0 0 1px var(--line); opacity: 0; transition: opacity var(--t-fast); }
  :is(.msg.agent, .plan) :global(.code:hover .copy), :is(.msg.agent, .plan) :global(.code .copy:focus-visible) { opacity: 1; }
  :is(.msg.agent, .plan) :global(.code .copy:hover) { color: var(--text); }
  :is(.msg.agent, .plan) :global(.code .lang) { position: absolute; top: 7px; right: 12px; font-size: 10px; color: var(--faint); text-transform: lowercase; transition: opacity var(--t-fast); }
  :is(.msg.agent, .plan) :global(.code:hover .lang) { opacity: 0; }
  :is(.msg.agent, .plan) :global(.code .c) { color: var(--faint); font-style: italic; }
  :is(.msg.agent, .plan) :global(.code .s) { color: var(--viz-3); }
  :is(.msg.agent, .plan) :global(.code .n) { color: var(--viz-2); }
  :is(.msg.agent, .plan) :global(.code .k) { color: var(--viz-1); font-weight: 600; }
  select, input { background: var(--hover); border: 0; border-radius: var(--r-s); padding: 6px 10px; color: var(--text); font: inherit; box-shadow: inset 0 0 0 1px var(--line); }
  .opt { max-width: 150px; font-size: var(--f-xs); }
  .compact { align-self: stretch; display: grid; gap: 2px; justify-items: center; text-align: center; padding: var(--s2) var(--s3); font-size: var(--f-xs);
             border-block: 1px dashed color-mix(in oklch, var(--warn) 55%, transparent); }
  .compact b { font-weight: 600; color: var(--warn); }
  .snap { align-self: center; max-width: min(720px, 100%); font-size: var(--f-xs); }
  .snap summary { cursor: pointer; text-align: center; }
  .snap pre { white-space: pre-wrap; overflow-wrap: anywhere; margin: var(--s2) 0 0; padding: var(--s3); border-radius: 10px; background: color-mix(in srgb, var(--text) 5%, transparent); }
  .check { display: flex; align-items: center; gap: var(--s2); }
  .warnchip { background: color-mix(in oklch, var(--warn) 22%, transparent); }
  .budget label { display: inline-flex; align-items: center; gap: 6px; }
  .budget input { width: 68px; font-size: var(--f-xs); padding: 3px 6px; }
  .feed { flex: 1; overflow-y: auto; padding: var(--s4); display: flex; flex-direction: column; gap: var(--s3); }
  .feed > :global(*) { flex-shrink: 0; }    /* картки з overflow: hidden інакше стискаються в смужку, щойно стрічка довша за вікно */
  .start, .ro { text-align: center; margin: auto; max-width: 460px; }
  .ro { margin: var(--s3) auto; }
  .msg { max-width: 860px; line-height: 1.55; animation: rise 260ms var(--ease) both; }
  .msg.user { align-self: flex-end; display: grid; justify-items: end; gap: 2px; }
  .acts { display: flex; gap: var(--s3); opacity: 0; transition: opacity var(--t-fast) var(--ease); }
  .msg.user:hover .acts, .msg.user:focus-within .acts { opacity: 1; }
  .acts button { border: 0; background: none; padding: 0; font-size: 11px; color: var(--muted); text-decoration: underline; text-underline-offset: 2px; }
  .acts button:hover:not(:disabled) { color: inherit; }
  .acts button:disabled { opacity: 0.5; text-decoration: none; }
  @media (hover: none) { .acts { opacity: 1; } }
  .undone { justify-self: stretch; text-align: left; }
  .undone ul { margin: var(--s1) 0 0; padding-left: var(--s4); overflow-wrap: anywhere; }
  .bubble { background: var(--accent-soft); border-radius: 18px 18px 4px 18px; padding: var(--s2) var(--s4); white-space: pre-wrap; overflow-wrap: anywhere; }
  .meta { font-size: 11px; }
  .msg.agent { font-size: var(--f-m); overflow-wrap: anywhere; }
  :is(.msg.agent, .plan) :global(p) { margin: 0 0 var(--s2); }
  :is(.msg.agent, .plan) :global(p:last-child) { margin-bottom: 0; }
  :is(.msg.agent, .plan) :global(h4) { margin: var(--s3) 0 var(--s1); font-size: var(--f-m); font-weight: 650; }
  :is(.msg.agent, .plan) :global(ul), :is(.msg.agent, .plan) :global(ol) { margin: 0 0 var(--s2); padding-left: 22px; }
  :is(.msg.agent, .plan) :global(li) { margin: 2px 0; }
  :is(.msg.agent, .plan) :global(code) { font-family: var(--mono, ui-monospace, Consolas, monospace); font-size: 0.9em; background: var(--hover); border-radius: 6px; padding: 1px 5px; }
  :is(.msg.agent, .plan) :global(pre) { margin: var(--s2) 0; padding: var(--s3); background: var(--hover); border-radius: var(--r-s); overflow-x: auto; box-shadow: inset 0 0 0 1px var(--line); }
  :is(.msg.agent, .plan) :global(pre code) { background: none; padding: 0; white-space: pre; }
  :is(.msg.agent, .plan) :global(.url) { color: var(--faint); font-size: 0.9em; }
  .caret { display: inline-block; width: 7px; height: 1em; margin-left: 2px; vertical-align: text-bottom; background: var(--accent); border-radius: 2px; animation: breathe 0.9s var(--ease) infinite; }
  .msg.err { background: color-mix(in oklch, var(--crit) 14%, transparent); border-radius: var(--r-s); padding: var(--s2) var(--s3); white-space: pre-wrap; }
  .turn { display: flex; align-items: center; gap: var(--s3); font-size: 11px; margin: var(--s1) 0; }
  .turn span { flex: 1; height: 1px; background: var(--line); }
  .turn.bad { color: var(--crit); }
  .tool { max-width: 860px; border-radius: var(--r-s); box-shadow: inset 0 0 0 1px var(--line); background: var(--hover); overflow: hidden; animation: rise 220ms var(--ease) both; }
  .tool.waiting { box-shadow: inset 0 0 0 1.5px var(--warn), 0 0 22px color-mix(in oklch, var(--warn) 22%, transparent); }
  .tool.bad .mark { color: var(--crit); }
  .thead { display: flex; align-items: center; gap: var(--s2); width: 100%; padding: 7px var(--s3); border: 0; background: none; text-align: left; font-size: var(--f-s); }
  .thead b { font-weight: 600; white-space: nowrap; }
  .line { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-family: var(--mono, ui-monospace, Consolas, monospace); font-size: var(--f-xs); }
  .mark { width: 16px; text-align: center; color: var(--ok); font-weight: 700; flex: none; }
  .waiting .mark { color: var(--warn); }
  .spin { display: inline-block; width: 10px; height: 10px; border-radius: 50%; border: 2px solid var(--line); border-top-color: var(--accent); animation: spin 0.8s linear infinite; }
  @keyframes spin { to { transform: rotate(360deg); } }
  .tbody, .askbox { padding: 0 var(--s3) var(--s3); display: grid; grid-template-columns: minmax(0, 1fr); gap: var(--s2); }
  .askbox .row { display: flex; flex-wrap: wrap; gap: var(--s2); }
  .dbox { padding: 0 var(--s3) var(--s2); }
  .q { display: grid; gap: var(--s2); }
  .q + .q { padding-top: var(--s2); border-top: 1px solid var(--line); }
  .qh { display: flex; align-items: baseline; flex-wrap: wrap; gap: var(--s2); }
  .qh i { font-style: normal; }
  .qh small { font-size: 11px; }
  .qopts { display: flex; flex-wrap: wrap; gap: var(--s2); }
  .qopt { display: grid; gap: 1px; text-align: left; max-width: 320px; padding: 6px 12px; border: 0; border-radius: 12px; background: rgb(var(--surface)); color: var(--text); box-shadow: inset 0 0 0 1px var(--line); transition: box-shadow var(--t-fast), background var(--t-fast); }
  .qopt:hover:not(:disabled) { box-shadow: inset 0 0 0 1.5px var(--accent); }
  .qopt.on { background: var(--accent-soft); box-shadow: inset 0 0 0 1.5px var(--accent); }
  .qopt b { font-weight: 600; font-size: var(--f-s); }
  .qopt small { font-size: 11px; line-height: 1.35; }
  .qown { max-width: 420px; font-size: var(--f-s); }
  .plan { border-left: 2px solid var(--accent); padding-left: var(--s3); max-height: 60vh; overflow: auto; }
  .plan.folded { max-height: 7.5em; overflow: hidden; mask-image: linear-gradient(#000 60%, transparent); }
  .qdone { padding: 0 var(--s3) var(--s2) calc(var(--s3) + 24px); font-size: var(--f-xs); display: grid; gap: 2px; }
  .denied { padding: 0 var(--s3) var(--s2) calc(var(--s3) + 24px); font-size: var(--f-xs); }
  pre { margin: 0; padding: var(--s2) var(--s3); border-radius: 10px; background: color-mix(in srgb, var(--text) 5%, transparent); font-family: var(--mono, ui-monospace, Consolas, monospace); font-size: var(--f-xs); white-space: pre-wrap; overflow-wrap: anywhere; max-height: 320px; overflow-y: auto; }
  pre.res.bad { box-shadow: inset 2px 0 0 var(--crit); }
  .child { font-size: var(--f-xs); padding-left: var(--s3); border-left: 2px solid var(--line); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .think { display: inline-flex; gap: 5px; }
  .now { display: flex; align-items: center; gap: var(--s3); padding: var(--s2) var(--s4); border-top: 1px solid var(--line); font-size: 12px; }
  .now .grow { flex: 1; }
  .jump { border: 0; background: none; padding: 0; cursor: pointer; color: var(--accent); font-size: 12px; text-decoration: underline; text-underline-offset: 3px; }
  .now.ask b { color: var(--warn); }
  .now.ask .think i { background: var(--warn); }
  .thought { font-size: 12px; padding-left: var(--s3); border-left: 2px solid var(--line); }
  .thought summary { cursor: pointer; }
  .thought div { white-space: pre-wrap; margin-top: var(--s1); }
  .peek { margin: 0; padding: 0 var(--s3) var(--s2) calc(var(--s3) + 22px); font-size: 11px; line-height: 1.45; white-space: pre-wrap; overflow-wrap: anywhere; max-height: 5em; overflow: hidden; }
  .peek.bad { color: var(--crit); }
  .bubble.pend { opacity: 0.6; box-shadow: inset 0 0 0 1px var(--line); }
  .lost { color: var(--warn); }
  .think i { width: 7px; height: 7px; border-radius: 50%; background: var(--accent); animation: breathe 1.2s var(--ease) infinite; }
  .think i:nth-child(2) { animation-delay: 0.2s; }
  .think i:nth-child(3) { animation-delay: 0.4s; }
  .composer { position: relative; display: flex; align-items: flex-end; gap: var(--s2); padding: var(--s3) var(--s4); border-top: 1px solid var(--line); }
  textarea { flex: 1; resize: none; background: var(--hover); border: 0; border-radius: 16px; padding: 9px 14px; color: var(--text); font: inherit; font-size: var(--f-m); line-height: 1.4; box-shadow: inset 0 0 0 1px var(--line); max-height: 220px; }
  textarea:focus { outline: none; box-shadow: inset 0 0 0 1.5px var(--accent); }
  .hints { position: absolute; left: var(--s4); bottom: calc(100% - 4px); display: grid; border-radius: var(--r-s); padding: var(--s1); min-width: 240px; z-index: 2; }
  .hints button { border: 0; background: none; text-align: left; padding: 5px 10px; border-radius: 8px; font-family: var(--mono, ui-monospace, Consolas, monospace); font-size: var(--f-xs); color: var(--text); }
  .hints button:hover { background: var(--hover); }
  .mentions { max-width: min(720px, calc(100% - 2 * var(--s4))); max-height: min(320px, 50vh); overflow-y: auto; }
  .mentions button { display: flex; gap: 8px; align-items: baseline; white-space: nowrap; overflow: hidden; }
  .mentions button.on { background: var(--hover); }
  .mentions b { font-weight: 500; overflow: hidden; text-overflow: ellipsis; }
  .mentions span { font-family: var(--font, inherit); overflow: hidden; text-overflow: ellipsis; }
  .mentions .chip { font-style: normal; font-family: var(--font, inherit); flex: none; }
  .newform, .hello { padding: var(--s5); display: grid; gap: var(--s3); max-width: 520px; }
  .hello { margin: auto; text-align: center; justify-items: center; }
  .newform label { display: grid; gap: 4px; font-size: var(--f-xs); }
  .newform .row { display: flex; gap: var(--s2); }
  /* Телефон: одна колонка, компактна шапка, аркуші замість списку й параметрів */
  .pick { flex: 1; min-width: 0; display: flex; align-items: center; gap: var(--s2); min-height: 44px; padding: 0; border: 0; background: none; text-align: left; }
  .pick h3 { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .arrow.down { transform: rotate(90deg); color: var(--muted); flex: none; }
  .icon.big { position: relative; width: 44px; height: 44px; font-size: 22px; }
  .alarm { position: absolute; top: 8px; right: 8px; width: 8px; height: 8px; border-radius: 50%; background: var(--warn); }
  .list { display: grid; gap: 2px; }
  .list .chat { min-height: 48px; padding: 0 var(--s3); font-size: var(--f-m); color: var(--text); gap: var(--s3); }
  .list .chat.new { color: var(--accent); }
  .list .chat small { color: var(--muted); font-size: var(--f-xs); max-width: 45%; text-align: right; }
  .look { width: 100%; min-height: 34px; padding: 0 var(--s3); margin-bottom: var(--s1); border: 0; border-radius: var(--r-s); background: var(--hover); box-shadow: inset 0 0 0 1px var(--line); font-size: var(--f-s); }
  .list .look { min-height: 44px; }
  .found { display: grid; grid-template-columns: minmax(0, 1fr); gap: 2px; }
  .found p { font-size: var(--f-xs); padding: var(--s1) var(--s3); margin: 0; }
  .piece { display: grid; gap: 2px; padding: var(--s2) var(--s3); border: 0; border-radius: var(--r-s); background: none; text-align: left; font-size: var(--f-xs); line-height: 1.4; overflow-wrap: anywhere; }
  .piece:hover { background: var(--hover); }
  .piece .muted { font-size: 11px; }
  .piece mark { background: color-mix(in oklch, var(--warn) 35%, transparent); color: inherit; border-radius: 3px; }
  .export { display: grid; gap: var(--s3); padding: 0 var(--s2); }
  .export p { font-size: var(--f-s); margin: 0; }
  .export textarea { width: 100%; height: min(48vh, 420px); max-height: none; resize: none; font: 12px/1.5 ui-monospace, Consolas, monospace; border-radius: var(--r-s); padding: var(--s3); border: 0; background: var(--hover); user-select: text; -webkit-user-select: text; }
  .export .row { display: flex; gap: var(--s2); }
  .list .bye { color: var(--crit); }
  .opts { display: grid; gap: var(--s2); padding: var(--s3); }
  .opts label { display: flex; align-items: center; justify-content: space-between; gap: var(--s3); font-size: var(--f-m); }
  .opts select { width: 55%; min-height: 40px; }
  .opts p { margin: 0; font-size: var(--f-xs); }
  .facts { display: grid; gap: var(--s2); padding: var(--s3); border-block: 1px solid var(--line); margin-bottom: var(--s2); font-size: var(--f-xs); overflow-wrap: anywhere; }
  .facts .limits { margin: 0; }
  .go { flex: none; width: 44px; height: 44px; border: 0; border-radius: 50%; background: var(--accent); color: var(--on-accent); font-size: 20px; font-weight: 700; line-height: 1; }
  .go:disabled { opacity: 0.45; }
  .go.stop { background: var(--crit); color: #fff; font-size: 14px; }
  .rules:has(.shut) { position: relative; padding-right: 52px; min-height: 48px; }
  .shut { position: absolute; top: 4px; right: 8px; width: 40px; height: 40px; font-size: 20px; }
  .ring { border: 0; background: none; padding: 5px; border-radius: 50%; }
  .hotline { color: var(--warn); }
  @media (max-width: 760px) {
    .shell, .shell.slim { grid-template-columns: minmax(0, 1fr); }
    header { padding: var(--s1) var(--s2) var(--s1) var(--s4); gap: var(--s2); }
    .title { max-width: none; width: 100%; margin: 0; }
    .feed { padding: var(--s3); }
    .now .whole { display: none; }
    .composer { padding: var(--s2); }
    .clip { width: 44px; height: 44px; }
    textarea { min-width: 0; min-height: 44px; }
    .find { padding: var(--s1) var(--s3); }
    .find .icon { width: 40px; height: 40px; }
    .newform { overflow-y: auto; }
    .acts button { min-height: 32px; }
    .qopts { display: grid; }
    .qopt { max-width: none; min-height: 44px; }
    .plan { max-height: none; }
  }
</style>
