<script lang="ts">
  // Агенти: помічник і вкладки власника. Сесії живуть у хості терміналів (окремий процес ядра),
  // вікно лише під'єднується — закриття вікна чи перезапуск ядра їх не зупиняє.
  import { onMount } from "svelte";
  import { slide } from "svelte/transition";
  import { agentAction, agents, core, isWeb, openAgent, why } from "$lib/core.svelte";
  import { locale, t } from "$lib/i18n.svelte";
  import { prefs } from "$lib/prefs.svelte";
  import type { ActionDef, AgentLimit, AgentSession, AgentsInfo } from "$lib/types";
  import Button from "$lib/ui/Button.svelte";
  import Dialog from "$lib/ui/Dialog.svelte";
  import Dot from "$lib/ui/Dot.svelte";
  import Term from "$lib/ui/Term.svelte";
  import Mcp from "./Mcp.svelte";

  let { toast }: { toast: (ok: boolean, text: string) => void } = $props();

  let info = $state<AgentsInfo | null>(null);
  let active = $state<string | null>(null);
  let adding = $state(false);
  $effect(() => { // немає Claude Code — пропонуємо того, хто є (AH-345)
    const ps = info?.providers;
    if (ps?.length && !ps.find((p) => p.id === form.provider)?.available) form.provider = ps.find((p) => p.available && p.id !== "custom")?.id ?? "custom";
  });
  let mcp = $state(false); // показано сервери MCP замість термінала
  // У браузері керувати може лише пристрій із правом на дії; вікно застосунку — завжди.
  const canAct = $derived(!isWeb || core.web.level === "full"); // розмови й термінал агентів — лише повний рівень (AH-257)
  let busy = $state(false);
  let ask = $state<{ def: ActionDef; run: () => void } | null>(null);
  let form = $state({ provider: "claude", title: "", cwd: "", command: "", model: "", effort: "", mode: "" });
  let now = $state(Date.now() / 1000);

  const current = $derived(info?.sessions.find((s) => s.id === active) ?? null);
  const helper = $derived(info?.jarvis.name ?? t("Помічник")); // помічник із Telegram: у кожному домі своє ім'я
  const tabs = $derived(info?.sessions.filter((s) => s.kind === "tab").length ?? 0);

  function when(ts: number): string {
    const d = new Date(ts * 1000);
    const time = d.toLocaleTimeString(locale(), { hour: "2-digit", minute: "2-digit" });
    return d.toDateString() === new Date().toDateString()
      ? time
      : d.toLocaleDateString(locale(), { day: "numeric", month: "short" }) + ", " + time;
  }
  // ---- стан сесії, ліміти підписки, параметри ----
  const MODEL: Record<string, string> = { fable: "Fable", opus: "Opus", sonnet: "Sonnet", haiku: "Haiku" };
  function effortName(e: string): string {
    return ({ low: t("Низьке"), medium: t("Середнє"), high: t("Високе"), xhigh: t("Дуже високе"), max: t("Максимальне") } as Record<string, string>)[e] ?? e;
  }
  function modeName(m: string): string {
    return ({
      manual: t("Питати дозволу"), default: t("Питати дозволу"), acceptEdits: t("Правки без запиту"), plan: t("План"),
      auto: t("Авто"), bypassPermissions: t("Без обмежень"), dontAsk: t("Не питати"),
    } as Record<string, string>)[m] ?? m;
  }
  function limitName(id: string): string {
    if (id === "five_hour") return t("5 годин");
    if (id === "seven_day") return t("Тиждень");
    if (id.startsWith("seven_day_")) return t("Тиждень") + " · " + id.slice(10);
    return id;
  }
  function span(sec: number): string {
    const m = Math.max(0, Math.round(sec / 60));
    if (m < 60) return t("{m} хв", { m });
    if (m < 1440) return t("{h} год {m} хв", { h: Math.floor(m / 60), m: m % 60 });
    return t("{d} д {h} год", { d: Math.floor(m / 1440), h: Math.floor((m % 1440) / 60) });
  }
  function limitTip(l: AgentLimit): string {
    if (!l.resets_at) return limitName(l.id);
    return l.expired ? t("Вікно вже оновилось. Нове значення прийде з першим ходом сесії.")
      : t("Оновиться через {t} ({at})", { t: span(l.resets_at - now), at: when(l.resets_at) });
  }
  function clock(sec: number): string {
    const s = Math.max(0, Math.round(sec));
    return s < 3600 ? `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`
      : `${Math.floor(s / 3600)}:${String(Math.floor((s % 3600) / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
  }
  const st = $derived(current?.status ?? null);
  const background = $derived((st?.subagents.length ?? 0) + (st?.tasks ?? 0));
  // Поточна модель як псевдонім зі списку (id на кшталт claude-fable-5-2 містить назву родини).
  const liveModel = $derived(
    (current?.alive && st?.model?.id && info?.options.models.find((m) => st.model!.id!.includes(m))) || current?.model || "",
  );
  const liveEffort = $derived((current?.alive && st?.effort) || current?.effort || "");
  const liveMode = $derived.by(() => {
    const m = (current?.alive && st?.mode) || current?.mode || "";
    return m === "default" ? "manual" : m;
  });
  // Параметри міняються перезапуском сесії з тією самою розмовою — лише коли вона вільна.
  const locked = $derived(busy || (!!current?.alive && (!!st?.working || background > 0)));
  const setTip = $derived(current?.alive
    ? t("Зміна перезапустить сесію з тією самою розмовою. Доступно, коли сесія вільна.")
    : t("Діятиме з наступного запуску сесії."));
  const canSet = $derived(!!current && current.kind === "tab" && current.provider === "claude");

  async function setOption(key: "model" | "effort" | "mode", value: string) {
    if (!current || !value) return;
    const id = current.id;
    ask = null;
    busy = true;
    try {
      info = await agentAction(id, { set: { [key]: value } });
      const later = info.changed?.some((c) => c.endsWith(":later"));
      if (info.changed?.length) toast(true, later ? t("Збережено. Діятиме з наступного запуску сесії.") : t("Сесію перезапущено з тією самою розмовою."));
    } catch (e) {
      toast(false, why(e, t("Ядро не відповіло.")));
      refresh();
    } finally {
      busy = false;
    }
  }

  function stateOf(s: AgentSession) {
    return s.alive ? "ok" : s.kind === "jarvis" ? "warn" : "unknown";
  }

  async function refresh() {
    if (!core.online) return;
    try {
      info = await agents();
      if (!info.sessions.some((s) => s.id === active)) active = info.sessions[0]?.id ?? null;
    } catch {}
  }
  async function act(fn: () => Promise<AgentsInfo>, done?: string) {
    ask = null;
    busy = true;
    try {
      info = await fn();
      if (info.opened) active = info.opened;
      if (done) toast(true, done);
      return true;
    } catch (e) {
      toast(false, why(e, t("Ядро не відповіло.")));
      return false;
    } finally {
      busy = false;
    }
  }
  async function create() {
    if (await act(() => openAgent({ ...form }))) {
      adding = false;
      form.title = "";
      form.command = "";
      form.model = form.effort = form.mode = "";
    }
  }
  function confirm(title: string, target: string, summary: string, run: () => void) {
    ask = { def: { id: "agents", title, target, summary, risk: "confirm", running: false }, run };
  }
  function close(s: AgentSession) {
    const run = () => act(() => agentAction(s.id, { close: true }));
    if (!s.alive) return run();
    confirm(t("Закрити сесію"), s.title,
      s.provider === "claude"
        ? t("Процес зупиниться, вкладка зникне. Розмова лишиться в історії Claude Code.")
        : t("Процес зупиниться, вкладка зникне."), run);
  }
  function restartHelper() {
    confirm(t("Перезапустити {name}", { name: helper }), helper,
      t("Сесія зупиниться й підніметься знову з тією самою розмовою. Хвилину {name} не відповідатиме в Telegram.", { name: helper }),
      () => act(() => agentAction("jarvis", { restart: true }), t("{name} перезапускається.", { name: helper })));
  }
  function pauseHelper(paused: boolean) {
    if (!paused) return void act(() => agentAction("jarvis", { paused: false }), t("{name} увімкнено, підніметься за хвилину.", { name: helper }));
    confirm(t("Зупинити {name}", { name: helper }), helper,
      t("Стоп-кран: сесія зупиниться й не підніматиметься, поки ви її не ввімкнете. У Telegram {name} мовчатиме.", { name: helper }),
      () => act(() => agentAction("jarvis", { paused: true }), t("{name} зупинено.", { name: helper })));
  }

  onMount(() => {
    refresh();
    const timer = setInterval(refresh, 3000);
    const tick1 = setInterval(() => (now = Date.now() / 1000), 1000);
    return () => { clearInterval(timer); clearInterval(tick1); };
  });
</script>

{#if info === null}
  <p class="muted empty">{core.online ? t("Завантажую…") : t("Ядро не відповідає")}</p>
{:else}
  <div class="strip rise">
    {#each info.sessions as s (s.id)}
      <button class={["tab", { on: s.id === active && !adding && !mcp }]} onclick={() => { active = s.id; adding = false; mcp = false; }}>
        <Dot state={stateOf(s)} size="s" />
        <span>{s.title}</span>
      </button>
    {/each}
    {#if canAct}
      <button class={["tab", "add", { on: adding }]} onclick={() => { adding = !adding; mcp = false; }} disabled={tabs >= info.max_tabs}
              title={t("Нова сесія")} aria-label={t("Нова сесія")}>+</button>
    {/if}
    <button class={["tab", { on: mcp }]} onclick={() => { mcp = !mcp; adding = false; }}
            title={t("Сервери MCP: інструменти для агентів")}>MCP</button>
    {#if info.limits}
      <div class="limits" title={t("Ліміти підписки Claude, як їх востаннє повідомила сесія ({t})", { t: when(info.limits.updated ?? 0) })}>
        {#each info.limits.items as l (l.id)}
          <div class={["limit", { hot: !l.expired && l.used >= 85, old: l.expired }]} title={limitTip(l)}>
            <span>{limitName(l.id)}</span>
            <span class="meter"><i style:width={(l.expired ? 0 : Math.min(100, l.used)) + "%"}></i></span>
            <span class="num">{l.expired ? "—" : Math.round(l.used) + "%"}</span>
          </div>
        {/each}
      </div>
    {/if}
  </div>

  {#if !info.host.ok}
    <article class="card glass-2 note">
      <p>{t("Хост терміналів не працює.")}</p>
      <p class="muted">{t("Ядро піднімає його саме протягом пів хвилини. Якщо ні — подробиці в logs\\ptyhost.log.")}</p>
    </article>
  {/if}

  {#if mcp}
    <Mcp {toast} {canAct} />
  {/if}

  {#if adding}
    <article class="card glass-2 form" transition:slide={{ duration: prefs.motion ? 180 : 0 }}>
      <h3>{t("Нова сесія")}</h3>
      <div class="providers">
        {#each info.providers as p (p.id)}
          <button class={["prov", { on: form.provider === p.id }]} disabled={!p.available}
                  onclick={() => (form.provider = p.id)}>
            <strong>{p.id === "custom" ? t("Своя команда") : p.title}</strong>
            <span class="muted">{p.available ? p.summary : t("Не знайдено на цьому комп'ютері.")}</span>
          </button>
        {/each}
      </div>
      {#if form.provider === "custom"}
        <label class="field"><span>{t("Команда")}</span>
          <input type="text" bind:value={form.command} spellcheck="false" autocomplete="off" placeholder="python -i" />
        </label>
      {/if}
      <label class="field"><span>{t("Назва")}</span>
        <input type="text" bind:value={form.title} maxlength="40" autocomplete="off" spellcheck="false"
               placeholder={t("за назвою провайдера")} />
      </label>
      <label class="field"><span>{t("Тека")}</span>
        <input type="text" bind:value={form.cwd} spellcheck="false" autocomplete="off" placeholder={info?.options?.cwd ?? ""} />
      </label>
      {#if form.provider === "claude"}
        <div class="field"><span>{t("Модель, зусилля, режим дозволів")}</span>
          <div class="picks">
            <select bind:value={form.model} aria-label={t("Модель")}>
              <option value="">{t("Модель: типова")}</option>
              {#each info.options.models as m (m)}<option value={m}>{MODEL[m] ?? m}</option>{/each}
            </select>
            <select bind:value={form.effort} aria-label={t("Зусилля")}>
              <option value="">{t("Зусилля: типове")}</option>
              {#each info.options.efforts as e (e)}<option value={e}>{effortName(e)}</option>{/each}
            </select>
            <select bind:value={form.mode} aria-label={t("Режим дозволів")}>
              <option value="">{t("Режим: типовий")}</option>
              {#each info.options.modes as m (m)}<option value={m}>{modeName(m)}</option>{/each}
            </select>
          </div>
        </div>
      {/if}
      <div class="row">
        <p class="muted grow">
          {form.provider === "claude"
            ? t("Сесія отримає сталий id і назву: після перезавантаження відкриється та сама розмова, а інші сесії знатимуть її за назвою.")
            : t("Після перезавантаження комп'ютера вкладка запуститься заново, без попереднього вмісту.")}
        </p>
        <Button kind="ghost" onclick={() => (adding = false)}>{t("Скасувати")}</Button>
        <Button kind="accent" {busy} disabled={form.provider === "custom" && !form.command.trim()} onclick={create}>
          {t("Відкрити")}
        </Button>
      </div>
    </article>
  {/if}

  {#if current && !adding && !mcp && !canAct}
    <article class="card glass-2 note">
      <p>{t("Цей пристрій не має права на термінал агентів, тому термінал сесії «{n}» закрито.", { n: current.title })}</p>
      <p class="muted">{t("Дати повний рівень можна на комп'ютері з Mozok або з пристрою власника: Налаштування → Доступ із мережі.")}</p>
    </article>
  {/if}

  {#if current && !adding && !mcp && canAct}
    <article class="card glass-2 session">
      <header>
        <div class="who">
          <strong>{current.title}</strong>
          <span class="muted num selectable">
            {current.alive ? t("працює з {t}", { t: when(current.started) })
              : current.missing ? t("не запущено")
              : t("завершено {t}", { t: when(current.ended ?? current.started) })}
            · {current.cwd}{#if current.session}{" · id " + current.session}{/if}
          </span>
        </div>
        {#if current.kind === "jarvis"}
          <Button kind="ghost" {busy} onclick={restartHelper}>{t("Перезапустити")}</Button>
          <Button kind="ghost" {busy} onclick={() => pauseHelper(true)}>{t("Стоп-кран")}</Button>
        {:else}
          {#if !current.alive}
            <Button {busy} onclick={() => act(() => agentAction(current.id, { reopen: true }))}>{t("Відкрити знову")}</Button>
          {/if}
          <Button kind="ghost" {busy} onclick={() => close(current)}>{t("Закрити")}</Button>
        {/if}
      </header>
      {#if st || canSet}
        <div class="status">
          {#if current.alive && st}
            <span class={["chip", "state", { busy: st.working && !st.attention, call: !!st.attention }]}
                  title={st.attention?.text ?? ""}>
              <Dot state={st.attention ? "warn" : st.working ? "ok" : "unknown"} size="s" />
              {#if st.attention}{t("Чекає на вас")}
              {:else if st.working}{t("Працює")}{#if st.since}<span class="num">{clock(now - st.since)}</span>{/if}
              {:else}{t("Вільна")}{/if}
            </span>
          {/if}
          {#if canSet}
            <select class="chip" value={liveModel} disabled={locked} aria-label={t("Модель")} title={t("Модель") + ". " + setTip}
                    onchange={(e) => setOption("model", e.currentTarget.value)}>
              {#if !liveModel}<option value="">{st?.model?.name ?? t("Модель: типова")}</option>{/if}
              {#each info.options.models as m (m)}
                <option value={m}>{current.alive && st?.model?.name && st.model.id?.includes(m) ? st.model.name : (MODEL[m] ?? m)}</option>
              {/each}
            </select>
            <select class="chip" value={liveEffort} disabled={locked} aria-label={t("Зусилля")}
                    title={t("Зусилля: скільки модель розмірковує") + ". " + setTip}
                    onchange={(e) => setOption("effort", e.currentTarget.value)}>
              {#if !liveEffort}<option value="">{t("Зусилля: типове")}</option>{/if}
              {#each info.options.efforts as e (e)}<option value={e}>{effortName(e)}</option>{/each}
            </select>
            <select class="chip" value={liveMode} disabled={locked} aria-label={t("Режим дозволів")}
                    title={t("Режим дозволів. У терміналі його перемикає Shift+Tab.") + " " + setTip}
                    onchange={(e) => setOption("mode", e.currentTarget.value)}>
              {#if !info.options.modes.includes(liveMode)}
                <option value="">{liveMode ? modeName(liveMode) : t("Режим: типовий")}</option>
              {/if}
              {#each info.options.modes as m (m)}<option value={m}>{modeName(m)}</option>{/each}
            </select>
          {:else}
            {#if st?.model?.name}
              <span class="chip">{st.model.name}{#if st.effort}{" · " + effortName(st.effort)}{/if}</span>
            {/if}
            {#if current.alive && st?.mode}
              <span class="chip" title={t("Режим дозволів. У терміналі його перемикає Shift+Tab.")}>{modeName(st.mode)}</span>
            {/if}
          {/if}
          {#if st?.fast && current.alive}<span class="chip">{t("Швидкий режим")}</span>{/if}
          {#if background > 0}
            <span class="chip task" title={st?.subagents.map((a) => a.type || t("субагент")).join(", ")}>
              <Dot state="ok" size="s" />{t("У фоні: {n}", { n: background })}
            </span>
          {/if}
          <span class="grow"></span>
          {#if st?.context?.pct != null}
            <span class={["chip", "ctx", { hot: st.context.pct >= 80 }]}
                  title={t("Заповнення контексту розмови: {a} з {b} токенів", { a: (st.context.tokens ?? 0).toLocaleString(locale()), b: (st.context.size ?? 0).toLocaleString(locale()) })}>
              {t("Контекст")}
              <span class="meter"><i style:width={Math.min(100, st.context.pct) + "%"}></i></span>
              <span class="num">{Math.round(st.context.pct)}%</span>
            </span>
          {/if}
        </div>
      {/if}
      {#if !current.missing && info.host.ok}
        {#key `${current.id}:${current.started}`}<Term id={current.id} url={info.host.url} onexit={refresh} />{/key}
      {/if}
    </article>
  {/if}

  {#if info.jarvis.name !== null && !mcp && !info.sessions.some((s) => s.kind === "jarvis" && s.alive)}
    <article class="card glass-2 note">
      {#if info.jarvis.paused}
        <div class="row">
          <p class="grow">{t("{name} зупинено стоп-краном і сам не підніметься.", { name: helper })}</p>
          <Button {busy} onclick={() => pauseHelper(false)}>{t("Увімкнути {name}", { name: helper })}</Button>
        </div>
      {:else}
        <p class="muted">{t("{name} зараз не в застосунку: він працює в окремому вікні консолі або ще піднімається.", { name: helper })}</p>
      {/if}
    </article>
  {/if}
{/if}

{#if ask}
  <Dialog action={ask.def} onconfirm={() => ask?.run()} oncancel={() => (ask = null)} />
{/if}

<style>
  .card { border-radius: var(--r-m); }
  .empty { padding: var(--s5); }
  .note { padding: var(--s4); display: grid; gap: var(--s1); }
  .grow { flex: 1; }
  .row { display: flex; align-items: center; gap: var(--s2); }

  .strip { display: flex; gap: var(--s2); flex-wrap: wrap; align-items: center; }
  .limits { margin-left: auto; display: flex; gap: var(--s4); flex-wrap: wrap; padding: 0 var(--s2); }
  .limit { display: flex; align-items: center; gap: var(--s2); font-size: var(--f-xs); color: var(--muted); }
  .limit.old { opacity: 0.55; }
  .meter { width: 56px; height: 5px; border-radius: 999px; background: var(--hover); overflow: hidden; box-shadow: inset 0 0 0 1px var(--line); }
  .meter i { display: block; height: 100%; border-radius: 999px; background: var(--accent); transition: width var(--t-fast) var(--ease); }
  .hot .meter i { background: var(--warn, #d9892b); }
  .hot .num { color: var(--text); font-weight: 600; }

  .status { display: flex; align-items: center; gap: var(--s2); flex-wrap: wrap; padding: 0 var(--s4) var(--s3); }
  .chip {
    display: inline-flex; align-items: center; gap: var(--s2); min-height: 26px; padding: 0 var(--s3); border: 0;
    border-radius: 999px; background: var(--hover); color: var(--muted); font-size: var(--f-xs); white-space: nowrap;
  }
  select.chip { color: var(--text); padding-right: var(--s2); cursor: pointer; }
  select.chip:disabled { opacity: 0.55; cursor: default; }
  select { font: inherit; font-size: var(--f-xs); }
  select option { background: rgb(var(--surface)); color: var(--text); }
  .chip.state.busy, .chip.task { color: var(--text); }
  .chip.state.call { color: var(--text); box-shadow: inset 0 0 0 1px var(--warn, #d9892b); }
  .chip.ctx { background: none; padding-right: 0; }
  .picks { display: flex; gap: var(--s2); flex-wrap: wrap; justify-content: flex-end; }
  .picks select {
    min-height: 32px; padding: 0 var(--s3); border: 0; border-radius: 999px; background: var(--hover);
    color: var(--text); box-shadow: inset 0 0 0 1px var(--line); font-size: var(--f-s);
  }
  .session:has(.status) { --term-h: max(320px, calc(100dvh - 242px)); }
  .tab {
    display: flex; align-items: center; gap: var(--s2); padding: var(--s2) var(--s4); min-height: 36px; border: 0;
    border-radius: 999px; background: var(--hover); color: var(--muted);
    transition: background var(--t-fast) var(--ease), color var(--t-fast);
  }
  .tab:hover:not(:disabled) { color: var(--text); }
  .tab.on { background: rgb(var(--surface) / 0.95); color: var(--text); font-weight: 600; box-shadow: 0 0 0 1px var(--line); }
  .tab.add { padding: 0; width: 36px; justify-content: center; font-size: 18px; }
  .tab:disabled { opacity: 0.4; }

  .form { padding: var(--s4); display: grid; gap: var(--s3); }
  h3 { font-size: var(--f-m); font-weight: 600; }
  .providers { display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: var(--s2); }
  .prov {
    display: grid; gap: 2px; text-align: left; padding: var(--s3) var(--s4); border: 0; border-radius: var(--r-s);
    background: var(--hover); box-shadow: inset 0 0 0 1px var(--line); transition: box-shadow var(--t-fast) var(--ease);
  }
  .prov .muted { font-size: var(--f-xs); }
  .prov.on { box-shadow: inset 0 0 0 2px var(--accent); }
  .prov:disabled { opacity: 0.5; }
  .field { display: flex; align-items: center; justify-content: space-between; gap: var(--s4); min-height: 32px; }
  input[type="text"] {
    width: min(420px, 60%); min-height: 32px; padding: var(--s1) var(--s4); border: 0; border-radius: 999px;
    background: var(--hover); box-shadow: inset 0 0 0 1px var(--line); user-select: text; -webkit-user-select: text;
  }
  input[type="text"]:focus { outline: none; box-shadow: inset 0 0 0 2px var(--accent); }
  input::placeholder { color: var(--faint); }

  .session { overflow: hidden; display: grid; --term-h: max(320px, calc(100dvh - 206px)); }
  header { display: flex; align-items: center; gap: var(--s2); padding: var(--s3) var(--s4); }
  .who { flex: 1; display: grid; min-width: 0; }
  .who .muted { font-size: var(--f-xs); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
</style>
