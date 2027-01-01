<script lang="ts">
  // Майстер першого запуску (AH-183): ліворуч кроки, праворуч агент, який допомагає їх пройти.
  // «Готово» ставить лише ядро після перевірки; ця сторінка показує стан і передає натискання людини.
  import { onMount } from "svelte";
  import { slide } from "svelte/transition";
  import { ApiError, agentAction, agents, chatPost, core, home, remote, setup, setupDo, setupTelegram, why } from "$lib/core.svelte";
  import { lang, t } from "$lib/i18n.svelte";
  import { prefs } from "$lib/prefs.svelte";
  import type { ActionDef, PreflightItem, SetupInfo, SetupStep, SetupVm } from "$lib/types";
  import { cli } from "$lib/chat/names";
  import Button from "$lib/ui/Button.svelte";
  import Dialog from "$lib/ui/Dialog.svelte";
  import Seg from "$lib/ui/Seg.svelte";
  import Mark from "$lib/ui/Mark.svelte";
  import Term from "$lib/ui/Term.svelte";
  import Chats from "./Chats.svelte";
  import HomeLink from "./HomeLink.svelte";
  import Profile from "./Profile.svelte";
  import Protect from "./Protect.svelte";
  import SetupDemo from "./SetupDemo.svelte";
  import SetupAgent from "./SetupAgent.svelte";

  let { toast, onclose }: { toast: (ok: boolean, text: string) => void; onclose: () => void } = $props();

  type Id = SetupStep["id"];
  let data = $state<SetupInfo | null>(null);
  let opened = $state<Id | null>(null);
  let busy = $state("");                          // яка дія зараз виконується
  let side = $state<"steps" | "agent">("steps");  // вузьке вікно: щось одне
  let ask = $state<{ def: ActionDef; run: () => void } | null>(null);
  let host = $state("");                          // адреса хоста терміналів
  let failed = $state<Partial<Record<Id, string>>>({});

  const settled = (s: SetupStep | undefined) => !!s && (s.state === "done" || s.state === "skipped" || s.state === "na");
  const step = (id: Id) => data?.steps.find((s) => s.id === id);
  const ready = $derived(data ? data.steps.filter(settled).length : 0);
  const withAgent = $derived(core.features?.agents !== false); // агентів вимкнено в ядрі: провести по кроках нема кому
  const agentReady = $derived(step("agent")?.state === "done");

  let seenFocus: string | null = null;
  let signingIn = false;
  const readyIn = (d: SetupInfo): string[] => { const r = d.steps.find((s) => s.id === "agent")?.ready; return Array.isArray(r) ? r : []; };
  function apply(next: SetupInfo) {
    const was = opened ? step(opened) : undefined, now = next.steps.find((s) => s.id === opened);
    if (!data) opened = next.next;
    else if (next.focus && next.focus !== seenFocus) { opened = next.focus; side = "steps"; }     // агент показує крок
    else if (was && !settled(was) && settled(now)) opened = next.next;                              // крок щойно завершився
    seenFocus = next.focus;
    const ready2 = readyIn(next), had = data ? readyIn(data) : ready2;      // агент увійшов — його термінал більше не потрібен; чужого не чіпаємо
    if (next.terminal && next.terminal_for && signingIn && ready2.includes(next.terminal_for) && !had.includes(next.terminal_for)) setupDo("terminal_close", {}, true).catch(() => {});
    data = next;
  }
  let gen = 0; // відповідь, що запізнилась після дії, не повертає старий стан
  async function refresh() {
    if (!core.online || busy) return;
    const mine = gen;
    try {
      const next = await setup();
      if (mine === gen) apply(next);
    } catch {}
  }
  async function act(id: Id | null, name: string, fn: () => Promise<SetupInfo>, quiet = false): Promise<boolean> {
    busy = name;
    gen++;
    if (id) delete failed[id];
    try {
      const r = await fn();
      apply(r);
      if (!quiet && r.result) toast(true, r.result);
      return true;
    } catch (e) {
      const text = why(e, t("Ядро не відповіло."));
      if (id) failed[id] = text;
      else toast(false, text);
      return false;
    } finally {
      busy = "";
    }
  }
  const go = (id: Id | null, action: string, params: Record<string, unknown> = {}, quiet = false) => act(id, action, () => setupDo(action, params), quiet);

  // ---- агент ----
  async function terminal(id: Id, what: string) {
    signingIn = what.endsWith("_login");           // встановлення саме каже, коли закінчило: його термінал не закриваємо
    if (!(await go(id, "terminal", { what }, true))) return;
    host = (await agents().catch(() => null))?.host.url ?? "";
  }
  // ---- перевірка перед початком (AH-216) ----
  let checksOpen = $state<boolean | null>(null);   // null — людина ще не чіпала: сама картка лише відкривається, на першу проблему
  const pre = $derived(data?.preflight ?? null);
  const checksShown = $derived(checksOpen ?? false);
  $effect(() => {
    if (checksOpen === null && pre && pre.problems > 0) checksOpen = true;   // повільні перевірки відповідають не одразу
  });
  async function fix(it: PreflightItem) {
    const f = it.fix;
    if (!f) return;
    if (f.step) { opened = f.step; side = "steps"; }
    if (remote()) return;                               // дії — лише у вікні на сервері; тут кнопка тільки відкриває крок
    if (f.action === "terminal") await terminal(f.step ?? "agent", String(f.params?.what ?? ""));
    else if (f.action) await go(null, f.action, f.params ?? {});
  }
  let starting = $state("");
  const who = $derived(data ? readyIn(data) : []);  // хто готовий: Claude Code, Codex
  async function startChat(provider: string) {
    starting = provider || "agent";
    const fresh = !data?.chat;
    if (await go(null, "chat", { lang: lang(), ...(provider ? { provider } : {}) }, true)) {
      side = "agent";
      if (fresh && data?.chat)
        await chatPost(data.chat, { send: t("Допоможи мені налаштувати Mozok крок за кроком. Подивись, що вже зроблено, і скажи, з чого почати.") })
          .catch((e) => toast(false, why(e, t("Ядро не відповіло."))));
    }
    starting = "";
  }

  // ---- віртуальна машина ----
  let folder = $state("");
  const mine = $derived.by((): SetupVm | undefined => { const s = step("vm"); return s?.vms?.find((m) => m.path === s.chosen); });
  function restartVm(m: SetupVm) {
    ask = {
      def: { id: "setup.vm_restart", title: t("Перезапустити віртуальну машину"), target: m.name, risk: "confirm", running: false, summary: t("Home Assistant не працюватиме кілька хвилин.") },
      run: () => { ask = null; go("vm", "vm_restart", { vm: m.path }); },
    };
  }

  // ---- серцебиття ----
  let notify = $state<string[]>([]);
  const nice = (s: string) => s.replace(/^notify\./, "").replace(/^mobile_app_/, "").replace(/_/g, " ");

  // ---- Telegram ----
  let token = $state("");
  let name = $state("");
  let rebind = $state(false);                     // помічник уже має бота, а людина дає іншого
  const holdHelper = (paused: boolean) => act("assistant", "hold", async () => { await agentAction("jarvis", { paused }); return setup(); }, true);
  async function begin(id: "alerts" | "assistant") {
    if (await act(id, "pair", () => setupTelegram({ token: token.trim(), purpose: id }), true)) token = "";
  }
  async function saveBot(id: "alerts" | "assistant") {
    if (await act(id, "save", () => setupTelegram({ save: true, name: name.trim() || undefined }), true)) { rebind = false; toast(true, t("Збережено.")); }
  }
  const pairOf = (id: Id) => (data?.pair && data.pair.private === (id === "assistant") ? data.pair : null);

  let showTerm = $state(false); // термінал помічника: перша відповідь Claude Code
  async function helperTerm() {
    showTerm = !showTerm;
    if (showTerm && !host) host = (await agents().catch(() => null))?.host.url ?? "";
  }

  onMount(() => {
    refresh();
    const a = setInterval(refresh, 4000);
    const b = setInterval(async () => {         // чекаємо на код у Telegram
      if (!data?.pair?.code || data.pair.found || busy || remote()) return;
      const mine = gen;
      try {
        const next = await setupTelegram({}, true);
        if (mine === gen) apply(next);
      } catch (e) {
        if (mine !== gen || !data) return;
        if (e instanceof ApiError && e.code === "pin") return void (data = { ...data, pair: data.pair && { ...data.pair, code: "" } });
        failed[data.pair?.private ? "assistant" : "alerts"] = why(e, t("Ядро не відповіло."));
        data = { ...data, pair: null };
      }
    }, 3000);
    return () => { clearInterval(a); clearInterval(b); home().catch(() => {}); };
  });
  $effect(() => {
    if (core.online && !data) refresh();
  });
</script>

{#snippet closedCode(show: () => unknown, wait: boolean)}
  <p>{t("Код для бота чекає. Щоб побачити його й продовжити, введіть PIN власника.")}</p>
  <div class="row"><Button kind="accent" busy={wait} onclick={show}>{t("Показати код")}</Button></div>
{/snippet}

{#snippet botForm(id: "alerts" | "assistant")}
  {const p = $derived(pairOf(id))}
  {#if p?.found}
    <p>{t("Код прийшов: {who}, бот {bot}.", { who: p.found, bot: p.bot })}</p>
    <div class="row">
      <Button kind="accent" busy={busy === "save"} disabled={id === "assistant" && !name.trim()} onclick={() => saveBot(id)}>{t("Зберегти")}</Button>
      <Button kind="ghost" onclick={() => act(id, "cancel", () => setupTelegram({ cancel: true }), true)}>{t("Скасувати")}</Button>
    </div>
  {:else if p && !p.code}
    {@render closedCode(() => act(id, "pair", () => setupTelegram({}), true), busy === "pair")}
    <div class="row bare"><Button kind="ghost" onclick={() => act(id, "cancel", () => setupTelegram({ cancel: true }), true)}>{t("Скасувати")}</Button></div>
  {:else if p}
    <p>{id === "assistant" ? t("Надішліть боту {bot} особистим повідомленням цей код:", { bot: p.bot }) : t("Надішліть цей код боту {bot}, у групу з ним або в канал, де він адміністратор:", { bot: p.bot })}</p>
    <div class="row"><code class="code num selectable">{p.code}</code><span class="muted">{t("Чекаю на код…")}</span></div>
    <div class="row bare"><Button kind="ghost" onclick={() => act(id, "cancel", () => setupTelegram({ cancel: true }), true)}>{t("Скасувати")}</Button></div>
  {:else}
    <form class="stack" onsubmit={(e) => { e.preventDefault(); if (token.trim()) begin(id); }}>
      <p class="muted">{t("У Telegram відкрийте @BotFather, надішліть /newbot і скопіюйте токен, який він дасть.")}</p>
      <label class="field"><span>{t("Токен бота")}</span>
        <input type="password" bind:value={token} autocomplete="off" spellcheck="false" placeholder="123456789:AA…" /></label>
      <p class="muted">{t("Токен зберігається у сховищі паролів; агенти його не бачать.")}</p>
      <div class="row"><Button kind="accent" busy={busy === "pair"} disabled={!token.trim()}>{t("Далі")}</Button></div>
    </form>
  {/if}
{/snippet}

{#snippet stepTerm()}
  {#if data?.terminal && host}
    <div class="term">{#key data.terminal}<Term id={data.terminal} url={host} onexit={refresh} />{/key}</div>
    <div class="row bare"><Button kind="ghost" onclick={() => go(null, "terminal_close", {}, true)}>{t("Закрити термінал")}</Button></div>
  {/if}
{/snippet}

{#snippet body(s: SetupStep)}
  {#if remote()}
    <p class="muted">{t("Кроки виконує власник; тут видно лише їхній стан.")}</p>
  {:else if (s.id === "agent" || s.id === "assistant") && !withAgent}
    <p class="muted">{t("Агентів вимкнено в config.yaml ядра (agents → enabled: false). Решта Mozok працює й без них.")}</p>
  {:else if s.state === "na" && s.id !== "vm"}
    <p class="muted">{t("Тут цей крок недоступний або не потрібен.")}</p>
  {:else if s.id === "agent"}
    <SetupAgent {s} busy={busy === "terminal"} onterminal={(what) => terminal("agent", what)} />
    {@render stepTerm()}
  {:else if s.id === "protect"}
    {#if s.state !== "wait"}<Protect {toast} bare onsaved={refresh} />{/if}
  {:else if s.id === "home"}
    <HomeLink {toast} bare />
    {#if s.state !== "done" && withAgent}
      <p class="muted">{t("Home Assistant ще немає? Попросіть агента: він допоможе обрати, де його тримати, і встановити.")}</p>
    {/if}
  {:else if s.id === "vm"}
    {#if s.job?.state === "running"}
      <p>{s.job.detail}</p>
      <div class="bar" role="progressbar" aria-valuenow={s.job.pct} aria-valuemin="0" aria-valuemax="100" aria-label={t("Створення віртуальної машини")}><i style:width={s.job.pct + "%"}></i></div>
    {:else}
      {#if s.job}<p class={{ error: s.job.state === "failed" }}>{s.job.detail}</p>{/if}
      {#if !s.found}
        <p class="muted">{t("Якщо Home Assistant працює на окремому пристрої, цей крок не потрібен.")}</p>
      {:else}
        {#each s.vms ?? [] as m (m.path)}
          <div class={["vm", { on: m.path === s.chosen }]}>
            <div class="it"><span class="selectable">{m.name}</span><span class="muted" title={m.path}>{m.running ? t("працює") : t("вимкнена")}</span></div>
            {#if m.path !== s.chosen}<Button busy={busy === "vm_pick"} onclick={() => go("vm", "vm_pick", { vm: m.path }, true)}>{t("Тут Home Assistant")}</Button>{/if}
          </div>
        {/each}
        {#if mine}
          <div class="row">
            {#if !mine.running}<Button kind="accent" busy={busy === "vm_start"} onclick={() => go("vm", "vm_start", { vm: mine.path })}>{t("Запустити")}</Button>
            {:else}<Button busy={busy === "vm_restart"} onclick={() => restartVm(mine)}>{t("Перезапустити")}</Button>{/if}
            <Button busy={busy === "vm_console"} onclick={() => go("vm", "vm_console", { vm: mine.path }, true)}>{t("Відкрити консоль")}</Button>
          </div>
        {:else}
          <form class="stack" onsubmit={(e) => { e.preventDefault(); go("vm", "vm_create", { folder: folder.trim() }, true); }}>
            <label class="field"><span>{t("Створити нову в теці")}</span>
              <input type="text" bind:value={folder} autocomplete="off" spellcheck="false" placeholder="D:\VM\HomeAssistant" /></label>
            <p class="muted">{t("Mozok завантажить офіційний образ Home Assistant OS (близько 550 МБ), створить машину й запустить її. Потрібно 40 ГБ вільного місця.")}</p>
            <div class="row"><Button busy={busy === "vm_create"} disabled={!folder.trim()}>{t("Створити й запустити")}</Button></div>
          </form>
        {/if}
      {/if}
    {/if}
  {:else if s.id === "heartbeat"}
    {#if s.state === "wait"}
      <p class="muted">{t("Стане доступним, коли Home Assistant буде під'єднано.")}</p>
    {:else if s.state !== "done"}
      <p>{t("Mozok щохвилини подає сигнал. Якщо сигналу немає 5 хвилин, Home Assistant покаже попередження.")}</p>
      {#if s.options?.length}
        <p class="muted">{t("Куди ще надіслати попередження:")}</p>
        <div class="row">
          {#each s.options as o (o)}
            <button class={["chip", { on: notify.includes(o) }]} aria-pressed={notify.includes(o)} title={o}
                    onclick={() => (notify = notify.includes(o) ? notify.filter((x) => x !== o) : [...notify, o])}>{nice(o)}</button>
          {/each}
        </div>
      {/if}
      <p class="muted">{t("У Home Assistant з'явиться автоматизація «Mozok: серцебиття».")}</p>
      <div class="row"><Button kind="accent" busy={busy === "heartbeat"} onclick={() => go("heartbeat", "heartbeat", { notify, lang: lang() })}>{t("Налаштувати")}</Button></div>
    {/if}
  {:else if s.id === "autostart"}
    {#if s.state !== "done"}
      <p class="muted">{t("Mozok створить задачу «Mozok» у Планувальнику Windows. Прав адміністратора не треба.")}</p>
      <div class="row"><Button kind="accent" busy={busy === "autostart"} onclick={() => go("autostart", "autostart")}>{t("Увімкнути")}</Button></div>
    {/if}
  {:else if s.id === "alerts"}
    {#if s.state !== "done"}{@render botForm("alerts")}{/if}
  {:else if s.id === "assistant"}
    {#if s.can_chat}
      <p class="muted">{t("Помічник працює в терміналі Claude Code з плагіном Telegram. Mozok може слухати цього бота й сам: тоді відповідає агент, якого вибрано в налаштуваннях, зокрема Codex.")}</p>
      <div class="row"><Button busy={busy === "to_chat"} onclick={() => act("assistant", "to_chat", () => setupTelegram({ to_chat: true }), true)}>{t("Перейти на розмову Mozok")}</Button></div>
    {/if}
    {#if s.via === "chat"}
      {#if s.ready}
        <p class="muted">{s.paused ? t("Помічник не читає й не виконує повідомлень, доки ви його не ввімкнете.") : s.state === "done" ? t("Напишіть боту в Telegram. Розмову видно й у розділі «Агенти».") : t("Розмову видно й у розділі «Агенти».")}</p>
        {#if s.buttons === false && !rebind && !pairOf("assistant")}
          <p class="muted">{t("Помічник може питати дозволу кнопками просто в чаті, а світло на ваше прохання вмикати одразу. Бот лишиться той самий, але треба ще раз надіслати йому код: так Mozok певен, що дозволяєте саме ви.")}</p>
          <div class="row"><Button busy={busy === "buttons"} onclick={() => { name = s.name ?? ""; act("assistant", "buttons", () => setupTelegram({ buttons: true }), true); }}>{t("Увімкнути кнопки в чаті")}</Button></div>
        {/if}
        {#if s.lights !== undefined}
          <div class="field"><span>{t("Світло, про яке ви просите в Telegram")}</span>
            <Seg value={s.lights ? "now" : "ask"} label={t("Світло, про яке ви просите в Telegram")} disabled={busy === "lights"} options={[["now", t("Вмикати одразу")], ["ask", t("Питати")]]}
                 onchange={(v: string) => { if ((v === "now") !== s.lights) act("assistant", "lights", () => setupTelegram({ lights: v === "now" }), true); }} /></div>
          <p class="muted">{t("Про решту змін помічник питає кнопками просто в чаті. Те, що ви позначили як небезпечне, йому недоступне.")}</p>
        {/if}
        <div class="row">
          <Button kind={s.paused ? "accent" : "plain"} busy={busy === "hold"} onclick={() => holdHelper(!s.paused)}>{s.paused ? t("Увімкнути") : t("Зупинити")}</Button>
          {#if !rebind && !pairOf("assistant")}<Button kind="ghost" onclick={() => { name = s.name ?? ""; rebind = true; }}>{t("Інший бот або ім'я")}</Button>{/if}
        </div>
      {:else}
        <p class="muted">{t("Бере інформацію про дім і просить змін так само, як агент у вікні: змінює щось лише після вашого схвалення. Потрібен окремий бот, не той, що надсилає сповіщення.")}</p>
      {/if}
      {#if s.missing?.includes("agent")}
        <p>{t("Спершу ввійдіть в агента, який відповідатиме: це перший крок майстра.")}</p>
        <div class="row"><Button kind="accent" onclick={() => (opened = "agent")}>{t("Відкрити крок")}</Button></div>
      {:else if !s.ready || rebind || pairOf("assistant")}
        <label class="field"><span>{t("Ім'я помічника")}</span>
          <input type="text" bind:value={name} maxlength="24" autocomplete="off" spellcheck="false" placeholder={t("Домовик")} /></label>
        {#if s.ready && name.trim() && name.trim() !== s.name}
          <div class="row"><Button busy={busy === "rename"} onclick={async () => { if (await act("assistant", "rename", () => setupTelegram({ rename: true, name: name.trim() }), true)) rebind = false; }}>{t("Лише змінити ім'я")}</Button></div>
        {/if}
        {@render botForm("assistant")}
      {/if}
    {:else if s.ready && s.state !== "done"}
      <p>{t("Першого разу Claude Code питає, чи довіряти теці помічника. Відкрийте термінал і дайте відповідь.")}</p>
      <div class="row"><Button kind={showTerm ? "plain" : "accent"} onclick={helperTerm}>{showTerm ? t("Сховати термінал") : t("Відкрити термінал")}</Button></div>
      {#if showTerm && host && s.state !== "error"}<div class="term"><Term id="jarvis" url={host} onexit={refresh} /></div>{/if}
    {:else if s.state !== "done"}
      <p class="muted">{t("Бере інформацію про дім і просить змін так само, як агент у вікні: змінює щось лише після вашого схвалення. Потрібен окремий бот, не той, що надсилає сповіщення.")}</p>
      {#if s.missing?.includes("claude") || s.missing?.includes("login")}
        <div class="field"><span>{t("Помічника веде Claude Code, під вашою підпискою Claude")}</span><Button kind="accent" busy={busy === "terminal"} onclick={() => terminal("assistant", s.missing?.includes("claude") ? "claude_install" : "claude_login")}>{s.missing.includes("claude") ? t("Встановити Claude Code") : t("Увійти в Claude Code")}</Button></div>
      {/if}
      {#if s.missing?.includes("bun")}
        <div class="field"><span>{t("Для зв'язку з Telegram потрібен Bun")}</span><Button busy={busy === "terminal"} onclick={() => terminal("assistant", "bun_install")}>{t("Встановити Bun")}</Button></div>
      {/if}
      {@render stepTerm()}
      {#if s.missing?.includes("plugin") && !s.missing.includes("claude")}
        <div class="field"><span>{t("Потрібен офіційний плагін Telegram для Claude Code")}</span><Button busy={busy === "assistant_plugin"} onclick={() => go("assistant", "assistant_plugin")}>{t("Встановити плагін")}</Button></div>
      {/if}
      {#if !s.missing?.length}
        <label class="field"><span>{t("Ім'я помічника")}</span>
          <input type="text" bind:value={name} maxlength="24" autocomplete="off" spellcheck="false" placeholder={t("Домовик")} /></label>
        {@render botForm("assistant")}
      {/if}
    {/if}
  {/if}
  {#if failed[s.id]}<p class="error" role="alert">{failed[s.id]}</p>{/if}
  {#if !remote() && s.id !== "agent" && (s.state === "todo" || s.state === "wait") && !(s.via === "chat" && s.ready)}
    <div class="row bare"><Button kind="ghost" onclick={() => go(s.id, "skip", { step: s.id }, true)}>{t("Пропустити")}</Button></div>
  {:else if !remote() && s.state === "skipped"}
    <div class="row"><Button onclick={() => go(s.id, "unskip", { step: s.id }, true)}>{t("Повернути крок")}</Button></div>
  {/if}
{/snippet}

{#if !data}
  <p class="muted empty">{core.online ? t("Завантажую…") : t("Ядро не відповідає")}</p>
{:else}
  {#if withAgent}<div class="narrow"><Seg bind:value={side} label={t("Майстер")} options={[["steps", t("Кроки")], ["agent", t("Агент")]]} /></div>{/if}
  <div class={["wiz", { alone: !withAgent }]}>
    <div class={["steps", { away: side !== "steps" }]}>
      <div class="top glass-2 rise">
        <div class="it">
          <h2>{data.left ? t("Налаштуймо ваш дім") : t("Усе налаштовано")}</h2>
          <p class="muted">{data.left ? t("Готово кроків: {a} з {b}. Перервати можна будь-коли: Mozok пам'ятає, де ви зупинились.", { a: ready, b: data.steps.length }) : t("Надішліть пробне сповіщення, щоб переконатись, що воно доходить.")}</p>
        </div>
        {#if !remote()}
          <div class="row">
            {#if !data.left}<Button kind="accent" busy={busy === "test"} onclick={() => go(null, "test", { lang: lang() })}>{t("Надіслати пробне")}</Button>{/if}
            <Button kind="ghost" onclick={async () => { if (data?.left || (await go(null, "hide", {}, true))) onclose(); }}>{data.left ? t("Закінчити пізніше") : t("Закрити майстер")}</Button>
          </div>
        {/if}
      </div>
      {#if (data.fresh || data.moving) && !remote()}<Profile {toast} bring moving={data.moving} cancelled={data.cancelled} />{/if}
      {#if data.demo && !remote() && (step("home")?.state !== "done" || data.demo.state !== "off")}
        <SetupDemo demo={data.demo} onchange={(next) => { if (!next) return refresh(); gen++; apply(next); }} />
      {/if}
      {#if pre}
        <article class={["step", "pre", "glass-2", "rise", pre.state, { on: checksShown }]}>
          <button class="head" aria-expanded={checksShown} onclick={() => (checksOpen = !checksShown)}>
            <span class="mark num" aria-hidden="true">{pre.state === "ok" ? "✓" : "!"}</span>
            <span class="it"><b>{t("Перевірка перед початком")}</b>
              <span class="muted">{pre.problems ? t("Потребує уваги: {n}", { n: pre.problems }) : t("Усе потрібне на місці")}</span></span>
          </button>
          {#if checksShown}
            <ul class="checks" transition:slide={{ duration: prefs.motion ? 180 : 0 }}>
              {#each pre.items as it (it.id)}
                <li class={it.state}>
                  <span class="dot" aria-hidden="true"></span>
                  <span class="it"><b>{it.title}<span class="sr">{": " + (it.state === "bad" ? t("проблема") : it.state === "warn" ? t("увага") : it.state === "ok" ? t("гаразд") : t("до відома"))}</span></b>
                    <span class="muted selectable">{it.detail}</span>
                    {#if it.note}<span class="muted selectable">{it.note}</span>{/if}</span>
                  {#if it.fix && (!remote() || it.fix.step)}
                    <Button kind={it.state === "bad" || it.state === "warn" ? "accent" : "ghost"} busy={!!it.fix.action && busy === it.fix.action} onclick={() => fix(it)}>{remote() && it.fix.action ? t("Відкрити крок") : it.fix.label}</Button>
                  {/if}
                </li>
              {/each}
            </ul>
          {/if}
        </article>
      {/if}
      {#each data.steps as s, i (s.id)}
        <article class={["step", "glass-2", "rise", s.state, { on: opened === s.id }]} style:--i={i + 1}>
          <button class="head" aria-expanded={opened === s.id} onclick={() => (opened = opened === s.id ? null : s.id)}>
            <span class="mark num" aria-hidden="true">{s.state === "done" ? "✓" : s.state === "error" ? "!" : s.state === "skipped" || s.state === "na" ? "–" : i + 1}</span>
            <span class="it"><b>{s.title}{#if s.optional && !settled(s)}<small class="muted">{" " + t("необов'язково")}</small>{/if}</b>
              <span class="muted">{s.state === "skipped" ? t("Пропущено") : s.detail}</span></span>
          </button>
          {#if opened === s.id}
            <div class="body" transition:slide={{ duration: prefs.motion ? 180 : 0 }}>
              <p class="muted">{s.summary}</p>
              {@render body(s)}
            </div>
          {/if}
        </article>
      {/each}
    </div>
    {#if withAgent}
    <div class={["agent", { away: side !== "agent" }]}>
      {#if data.chat && !remote()}
        {#key data.chat}<Chats {toast} lock={data.chat} />{/key}
      {:else}
        <div class="invite glass-2 rise" style:--i={2}>
          <Mark kind="random3d" size={180} steady />
          <h3>{t("Агент проведе вас по кроках")}</h3>
          <p class="muted">{agentReady ? t("Він бачить, що вже готово, шукає Home Assistant у мережі, пояснює незрозуміле. Кожну зміну підтверджуєте ви.") : t("Спершу підготуйте агента: це перший крок ліворуч. Решту кроків можна пройти й без нього.")}</p>
          {#if !remote() && who.length > 1}
            <div class="row">{#each who as p (p)}<Button kind={p === "claude" ? "accent" : "plain"} disabled={!!starting} busy={starting === p} onclick={() => startChat(p)}>{t("Почати з {name}", { name: cli(p) })}</Button>{/each}</div>
          {:else if !remote()}<Button kind="accent" disabled={!agentReady} busy={!!starting} onclick={() => startChat(who[0] ?? "")}>{t("Почати з агентом")}</Button>{/if}
        </div>
      {/if}
    </div>
    {/if}
  </div>
{/if}

{#if ask}
  <Dialog action={ask.def} onconfirm={() => ask?.run()} oncancel={() => (ask = null)} />
{/if}

<style>
  .empty { padding: var(--s6); text-align: center; }
  .narrow { display: none; }
  .wiz { flex: 1; min-height: 0; display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: var(--s4); }
  .alone { grid-template-columns: minmax(0, 1fr); }
  /* Рядки — за вмістом: інакше картки з overflow: hidden стискаються й ховають форму. Поле з боків — щоб не різати тіні. */
  .steps { overflow-y: auto; min-height: 0; display: grid; grid-auto-rows: max-content; gap: var(--s3); align-content: start; margin: 0 -12px; padding: 0 12px var(--s3); }
  .agent { min-height: 0; display: flex; flex-direction: column; }
  .top, .step, .invite { border-radius: var(--r-m); }
  .top { padding: var(--s4); display: flex; align-items: center; gap: var(--s3); flex-wrap: wrap; }
  .top .it { flex: 1 1 240px; }
  h2 { font-size: var(--f-l); font-weight: 500; letter-spacing: -0.02em; }
  h3 { font-size: var(--f-m); font-weight: 600; }
  .it { flex: 1; min-width: 0; display: grid; }
  .step { overflow: hidden; }
  .head { display: flex; align-items: center; gap: var(--s3); width: 100%; padding: var(--s3) var(--s4); border: 0; background: none; text-align: left; transition: background var(--t-fast) var(--ease); }
  .head:hover { background: var(--hover); }
  .head b { font-weight: 600; }
  .head small { font-weight: 400; font-size: var(--f-xs); margin-left: var(--s1); }
  .head .it > .muted { font-size: var(--f-xs); }
  .mark { flex: none; display: grid; place-items: center; width: 28px; height: 28px; border-radius: 50%; background: var(--hover); color: var(--muted); font-weight: 600; font-size: var(--f-s); }
  .on .mark { background: var(--accent); color: var(--on-accent); }
  .done .mark { background: color-mix(in oklch, var(--ok) 24%, transparent); color: var(--ok); }
  .error .mark, .pre.bad .mark { background: color-mix(in oklch, var(--crit) 22%, transparent); color: var(--crit); }
  .pre.ok .mark { background: color-mix(in oklch, var(--ok) 24%, transparent); color: var(--ok); }
  .pre.warn .mark { background: color-mix(in oklch, var(--warn) 26%, transparent); color: var(--warn); }
  .checks { list-style: none; margin: 0; display: grid; gap: var(--s3); padding: 0 var(--s4) var(--s4) calc(var(--s4) + 28px + var(--s3)); }
  .checks li { display: flex; align-items: center; gap: var(--s3); flex-wrap: wrap; }
  .checks .it { flex: 1 1 220px; }
  .checks .it > .muted { font-size: var(--f-xs); }
  .checks .dot { flex: none; width: 8px; height: 8px; border-radius: 50%; background: var(--muted); align-self: start; margin-top: 7px; }
  .checks .ok .dot { background: var(--ok); }
  .checks .warn .dot { background: var(--warn); }
  .checks .bad .dot { background: var(--crit); }
  .sr { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); white-space: nowrap; }
  .body { display: grid; gap: var(--s3); padding: 0 var(--s4) var(--s4) calc(var(--s4) + 28px + var(--s3)); }
  .stack { display: grid; gap: var(--s3); }
  .row { display: flex; align-items: center; gap: var(--s2); flex-wrap: wrap; }
  .row.bare { margin-left: calc(-1 * var(--s4)); }  /* текст кнопки без тла — по лівому краю тексту кроку */
  .field { display: flex; align-items: center; justify-content: space-between; gap: var(--s3); min-height: 32px; flex-wrap: wrap; }
  p.error { color: var(--crit); }
  input {
    width: min(300px, 100%); min-height: 32px; padding: var(--s1) var(--s4); border: 0; border-radius: 999px;
    background: var(--hover); color: var(--text); box-shadow: inset 0 0 0 1px var(--line); font: inherit; user-select: text; -webkit-user-select: text;
  }
  input:focus { outline: none; box-shadow: inset 0 0 0 2px var(--accent); }
  input::placeholder { color: var(--faint); }
  .code { font-family: "Cascadia Mono", Consolas, monospace; font-size: 26px; letter-spacing: 0.18em; padding: var(--s1) var(--s4); border-radius: var(--r-s); background: var(--accent-soft); color: var(--text); }
  .chip { padding: var(--s1) var(--s3); min-height: 32px; border: 0; border-radius: 999px; background: var(--hover); color: var(--muted); }
  .chip.on { background: var(--accent); color: var(--on-accent); font-weight: 600; }
  .vm { display: flex; align-items: center; gap: var(--s3); padding: var(--s2) var(--s3); border-radius: var(--r-s); background: var(--hover); }
  .vm.on { box-shadow: inset 0 0 0 2px var(--accent); }
  .vm .muted { font-size: var(--f-xs); }
  .bar { height: 6px; border-radius: 999px; background: var(--hover); overflow: hidden; }
  .bar i { display: block; height: 100%; background: var(--accent); border-radius: 999px; transition: width 400ms var(--ease); }
  .term { --term-h: 260px; border-radius: var(--r-s); overflow: hidden; box-shadow: inset 0 0 0 1px var(--line); }
  .invite { flex: 1; padding: var(--s6); display: grid; gap: var(--s3); align-content: center; justify-items: center; text-align: center; }
  .invite p { max-width: 42ch; }

  @media (max-width: 1000px) {
    .narrow { display: block; }
    .wiz { grid-template-columns: minmax(0, 1fr); }
    .away { display: none; }
    .body { padding-left: var(--s4); }
  }
</style>
