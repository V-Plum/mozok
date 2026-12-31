<script lang="ts">
  import { copyText } from "$lib/menu";
  // Розмови з агентом (AH-174): власна оболонка замість термінала. Ядро веде Claude Code у режимі потоку,
  // сюди приходять готові події: текст, виклики інструментів, запити дозволів, підсумок ходу.
  import { onMount, tick } from "svelte";
  import { slide } from "svelte/transition";
  import { ApiError, chatExport, chatFile, chatNew, chatPost, chats as loadChats, chatsSearch, chatView, core, isWeb, ui, why } from "$lib/core.svelte";
  import { t } from "$lib/i18n.svelte";
  import { toolName } from "$lib/tool";
  import { prefs } from "$lib/prefs.svelte";
  import { phone, touch } from "$lib/phone.svelte";
  import { budgetText } from "$lib/budget";
  import type { ActionDef, ChatEvent, ChatFound, ChatMeta, ChatsInfo, ChatView, UndoPlan } from "$lib/types";
  import Button from "$lib/ui/Button.svelte";
  import Dialog from "$lib/ui/Dialog.svelte";
  import Sheet from "$lib/ui/Sheet.svelte";
  import Composer from "$lib/chat/Composer.svelte";
  import Export from "$lib/chat/Export.svelte";
  import Limits from "$lib/chat/Limits.svelte";
  import ChatList from "$lib/chat/ChatList.svelte";
  import Markdown from "$lib/chat/Markdown.svelte";
  import Message from "$lib/chat/Message.svelte";
  import NewChat from "$lib/chat/NewChat.svelte";
  import Options from "$lib/chat/Options.svelte";
  import ToolCard from "$lib/chat/ToolCard.svelte";
  import { blocksOf, isAgent, tid, todosOf, type Replies, type ToolBlock } from "$lib/chat/blocks";
  import { cli, effortName, hhmm, MODEL, modeName, num, sizeOf, span, type Att } from "$lib/chat/names";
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
  let replies = $state<Replies>({ picks: {}, own: {}, remarks: {}, sent: {} });   // недописані відповіді на питання й плани
  let ask = $state<{ def: ActionDef; run: () => void } | null>(null);
  let feed = $state<HTMLDivElement | null>(null);
  let input = $state<HTMLTextAreaElement | null>(null);
  let atts = $state<Att[]>([]);          // вкладення до наступного повідомлення
  let slim = $state(localStorage.getItem("cc.chatlist") === "1"); // список розмов згорнуто
  $effect(() => localStorage.setItem("cc.chatlist", slim ? "1" : "0"));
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
  const fresh = $derived(form.provider || (info?.available ? "claude" : "codex"));   // з ким буде нова розмова
  const quota = $derived(isCodex ? info?.codex?.limits : info?.limits);
  const planTitle = $derived(isCodex ? t("Ліміти підписки ChatGPT, як їх востаннє повідомив Codex") : t("Ліміти підписки Claude, як їх востаннє повідомила сесія в терміналі"));
  function offer(provider: string | undefined, model: string): { models: { id: string; title: string }[]; efforts: string[] } {
    if (provider !== "codex") return { models: (info?.models ?? []).map((m) => ({ id: m, title: MODEL[m] ?? m })), efforts: info?.efforts ?? [] };
    const all = info?.codex?.models ?? [], one = all.find((m) => m.id === (model || all.find((x) => x.default)?.id));
    return { models: all, efforts: one?.efforts ?? info?.codex?.efforts ?? [] };
  }

  const roleOf = (id?: string) => info?.roles?.find((r) => r.id === id);
  // розмова з роллю (AH-235) — лише в режимах, де про зміни питають
  const modesOf = (role?: string) => (info?.modes ?? []).filter((m) => !role || m === "manual" || m === "plan");

  // ---- показ ----
  const blocks = $derived(blocksOf(events));

  const isWaiting = (b: ToolBlock) => !!b.ask && !b.answer && !b.ask.stale && (view?.pending ?? []).includes(b.ask.req ?? "");
  // Тимчасові дозволи розмови (AH-240): показуємо те, що називає ядро, — його годинник вирішує, чи дозвіл ще діє.
  const temps = $derived(Object.entries(current?.allow_until ?? {}).sort((a, b) => a[1] - b[1]));
  $effect(() => {                // коли спливає найближчий — перечитати розмови (не частіше ніж раз на 20 с)
    if (!temps.length) return;
    const id = setTimeout(() => refreshList(), Math.min(2 ** 31 - 1, Math.max(20000, temps[0][1] * 1000 - Date.now() + 1500)));
    return () => clearTimeout(id);
  });
  // Нова модель може не мати вибраного зусилля: тоді воно повертається до типового разом із моделлю.
  function pickModel(model: string) {
    const keeps = !current?.effort || offer(current?.provider, model).efforts.includes(current.effort);
    post({ options: { model, ...(keeps ? {} : { effort: "" }) } });
  }
  const staleLimits = $derived(isCodex
    ? t("Mozok зараз не має свіжих даних про ліміт підписки: Codex надсилає їх під час ходу. Межа ліміту може спрацювати запізно або не спрацювати. Межі часу й кроків діють завжди.")
    : t("Mozok зараз не має свіжих даних про ліміт підписки: їх дає сесія в терміналі, поки працює. Межа ліміту може спрацювати запізно або не спрацювати. Межі часу й кроків діють завжди."));
  const asksQuestion = $derived(blocks.some((b) => b.kind === "tool" && isWaiting(b) && !!b.ask?.question));
  // Що агент робить просто зараз і скільки це триває. Годинник ядра може відрізнятись від нашого — зсув беремо з відповіді.
  let clock = $state(Date.now() / 1000);
  let skew = 0;
  const secs = (since: number | undefined) => (since ? Math.max(0, Math.round(clock - skew - since)) : 0);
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

  const todos = $derived(todosOf(events));   // список справ агента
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

  // ---- зв'язок ----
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
    sending = true;
    stick = true;
    try {
      apply(await chatPost(active, { send: text, after: events.length ? events[events.length - 1].seq : 0,
        ...(atts.length ? { files: atts.map(({ name, type, data }) => ({ name, type, data })) } : {}) }));
      draft = "";
      for (const a of atts) if (a.url) URL.revokeObjectURL(a.url);
      atts = [];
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
  function pick(id: string) { adding = false; sheet = ""; wanted = null; active = id; }
  function startNew() { adding = true; sheet = ""; form.cwd = info?.default_cwd ?? ""; }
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
  function scrolled() {
    if (feed) stick = feed.scrollHeight - feed.scrollTop - feed.clientHeight < 60;
  }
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

{#snippet context()}
  {#if ctx != null}
    <div class="ctx" role="img" aria-label={t("Зайнято контексту: {n} %", { n: Math.round(ctx) })}
         title={t("Зайнято контексту: {a} з {b} токенів", { a: num(view?.info.context_tokens ?? 0), b: num(view?.info.context_window ?? 0) }) + (ctx > 80 ? ". " + t("Коли контекст заповниться, розмова стиснеться: раніше сказане лишиться в переказі.") : "")}>
      <Ring value={ctx} size={34} thick={4} color={ctx > 80 ? "var(--warn)" : "var(--accent)"}><b class="num">{Math.round(ctx)}</b></Ring>
    </div>
  {/if}
{/snippet}

{#snippet titleBox()}
  <input class="title" {@attach grab} bind:value={newTitle} maxlength="60" spellcheck="false" aria-label={t("Назва розмови")}
         onblur={rename} onkeydown={(e) => { if (e.key === "Enter") rename(); else if (e.key === "Escape") renaming = false; }} />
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
    {#if !lock && !phone.current}
      <ChatList {info} {active} {canAct} {found} bind:look {slim} onpick={pick} onnew={startNew} ongo={goTo} onfold={() => (slim = !slim)} />
    {/if}

    <section class="glass-2 rise" style:--i={1}>
      {#if adding}
        <NewChat {info} bind:form {fresh} {offer} {modesOf} {roleOf} oncreate={create} oncancel={() => (adding = false)} />
      {:else if !current}
        <div class="hello">
          <h3>{t("Розмов ще немає")}</h3>
          <p class="muted">{t("Тут агент працює у власному вікні Mozok: відповіді, дії та запити дозволів — картками, без термінала.")}</p>
          {#if canAct}<Button kind="accent" onclick={startNew}>{t("Нова розмова")}</Button>{/if}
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
            <Limits {quota} title={planTitle} />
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
            {#if b.kind === "tool"}
              <ToolCard {b} waiting={isWaiting(b)} {busy} {canAct} bind:open bind:replies {post} />
            {:else}
              <Message {b} {busy} locked={!!lock} {thumb} onzoom={(src) => (zoom = src)} onundo={undoFrom} onbranch={branchFrom} />
            {/if}
          {/each}
          {#if view?.partial}
            <Markdown live text={view.partial} />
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
          <Composer {active} {busy} {sending} stopping={view?.phase?.what === "stopping"} commands={view?.info.commands} bind:draft bind:atts bind:input {toast} {post} onsend={send} />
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
    <Export {exported} {toast} />
  </Sheet>
{/if}
{#if sheet === "list" && info}
  <Sheet title={t("Розмови")} onclose={() => (sheet = "")}>
    <ChatList {info} {active} {canAct} {found} bind:look onpick={pick} onnew={startNew} ongo={goTo} />
  </Sheet>
{:else if sheet === "options" && current && info}
  <Sheet title={current.title} onclose={() => (sheet = "")}>
    <Options {current} {view} {busy} {canAct} canExport={!exporting && events.length > 0} {isCodex} {ctx} {quota} {planTitle} {staleLimits} temps={temps.length} {offer} {modesOf} {pickModel} {post}
             onclose={() => (sheet = "")} onfind={() => find(true)} onexport={exportChat} onrename={() => { newTitle = current.title; renaming = true; }}
             onbudget={() => { if (!budgetOpen) openBudget(); }} onrules={() => (rulesOpen = true)} onend={() => close(current)} />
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
  .slim .badge { position: absolute; transform: translate(10px, -9px); padding: 0 5px; }
  .arrow { display: inline-block; width: 12px; text-align: center; font-size: 15px; line-height: 1; transition: transform 220ms var(--ease); }
  .atts { display: flex; flex-wrap: wrap; gap: 6px; padding: var(--s2) var(--s4) 0; border-top: 1px solid var(--line); }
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
  .limit { display: flex; align-items: center; gap: var(--s2); color: var(--muted); }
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
  select, input { background: var(--hover); border: 0; border-radius: var(--r-s); padding: 6px 10px; color: var(--text); font: inherit; box-shadow: inset 0 0 0 1px var(--line); }
  .opt { max-width: 150px; font-size: var(--f-xs); }
  .warnchip { background: color-mix(in oklch, var(--warn) 22%, transparent); }
  .budget label { display: inline-flex; align-items: center; gap: 6px; }
  .budget input { width: 68px; font-size: var(--f-xs); padding: 3px 6px; }
  .feed { flex: 1; overflow-y: auto; padding: var(--s4); display: flex; flex-direction: column; gap: var(--s3); }
  .feed > :global(*) { flex-shrink: 0; }    /* картки з overflow: hidden інакше стискаються в смужку, щойно стрічка довша за вікно */
  .start, .ro { text-align: center; margin: auto; max-width: 460px; }
  .ro { margin: var(--s3) auto; }
  .tool { max-width: 860px; border-radius: var(--r-s); box-shadow: inset 0 0 0 1px var(--line); background: var(--hover); overflow: hidden; animation: rise 220ms var(--ease) both; }
  .tool.waiting { box-shadow: inset 0 0 0 1.5px var(--warn), 0 0 22px color-mix(in oklch, var(--warn) 22%, transparent); }
  .thead { display: flex; align-items: center; gap: var(--s2); width: 100%; padding: 7px var(--s3); border: 0; background: none; text-align: left; font-size: var(--f-s); }
  .thead b { font-weight: 600; white-space: nowrap; }
  .q { display: grid; gap: var(--s2); }
  .q + .q { padding-top: var(--s2); border-top: 1px solid var(--line); }
  .think { display: inline-flex; gap: 5px; }
  .now { display: flex; align-items: center; gap: var(--s3); padding: var(--s2) var(--s4); border-top: 1px solid var(--line); font-size: 12px; }
  .now .grow { flex: 1; }
  .jump { border: 0; background: none; padding: 0; cursor: pointer; color: var(--accent); font-size: 12px; text-decoration: underline; text-underline-offset: 3px; }
  .now.ask b { color: var(--warn); }
  .now.ask .think i { background: var(--warn); }
  .think i { width: 7px; height: 7px; border-radius: 50%; background: var(--accent); animation: breathe 1.2s var(--ease) infinite; }
  .think i:nth-child(2) { animation-delay: 0.2s; }
  .think i:nth-child(3) { animation-delay: 0.4s; }
  .newform, .hello { padding: var(--s5); display: grid; gap: var(--s3); max-width: 520px; }
  .hello { margin: auto; text-align: center; justify-items: center; }
  /* Телефон: одна колонка, компактна шапка, аркуші замість списку й параметрів */
  .pick { flex: 1; min-width: 0; display: flex; align-items: center; gap: var(--s2); min-height: 44px; padding: 0; border: 0; background: none; text-align: left; }
  .pick h3 { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .arrow.down { transform: rotate(90deg); color: var(--muted); flex: none; }
  .icon.big { position: relative; width: 44px; height: 44px; font-size: 22px; }
  .alarm { position: absolute; top: 8px; right: 8px; width: 8px; height: 8px; border-radius: 50%; background: var(--warn); }
  .list { display: grid; gap: 2px; }
  .look { width: 100%; min-height: 34px; padding: 0 var(--s3); margin-bottom: var(--s1); border: 0; border-radius: var(--r-s); background: var(--hover); box-shadow: inset 0 0 0 1px var(--line); font-size: var(--f-s); }
  .found { display: grid; grid-template-columns: minmax(0, 1fr); gap: 2px; }
  .rules:has(.shut) { position: relative; padding-right: 52px; min-height: 48px; }
  .shut { position: absolute; top: 4px; right: 8px; width: 40px; height: 40px; font-size: 20px; }
  .ring { border: 0; background: none; padding: 5px; border-radius: 50%; }
  @media (max-width: 760px) {
    .shell, .shell.slim { grid-template-columns: minmax(0, 1fr); }
    header { padding: var(--s1) var(--s2) var(--s1) var(--s4); gap: var(--s2); }
    .title { max-width: none; width: 100%; margin: 0; }
    .feed { padding: var(--s3); }
    .now .whole { display: none; }
    .find { padding: var(--s1) var(--s3); }
    .find .icon { width: 40px; height: 40px; }
  }
</style>
