<script lang="ts">
  // Сторонні сервери MCP для агентів. Mozok свого сховища не має: усе робить офіційний CLI,
  // тому сесії тут і поза Mozok бачать той самий набір. Значень секретів інтерфейс не отримує —
  // лише назви змінних і заголовків; при зміні порожнє поле значення означає «лишити як є».
  import { onMount } from "svelte";
  import { slide } from "svelte/transition";
  import { mcpAction, mcpAdd, mcpList, type McpAgent, type McpInfo, type McpLists, type McpServer } from "$lib/agents/mcp";
  import { cli } from "$lib/chat/names";
  import { core, why } from "$lib/core.svelte";
  import { locale, t } from "$lib/i18n.svelte";
  import { prefs } from "$lib/prefs.svelte";
  import type { ActionDef, Health } from "$lib/types";
  import Button from "$lib/ui/Button.svelte";
  import Dialog from "$lib/ui/Dialog.svelte";
  import Dot from "$lib/ui/Dot.svelte";
  import Seg from "$lib/ui/Seg.svelte";

  let { toast, canAct = true }: { toast: (ok: boolean, text: string) => void; canAct?: boolean } = $props();

  type Pair = { k: string; v: string; kept: boolean };
  type Form = {
    agent: McpAgent | "both"; edit: string | null; name: string; transport: string; scope: string; command: string; args: string; url: string;
    env: Pair[]; headers: Pair[]; argsHidden: boolean; urlHidden: boolean;
  };

  let info = $state<McpLists>({});
  let chosen = $state<McpAgent | null>(null);
  let errors = $state<Record<McpAgent, string>>({ claude: "", codex: "" });
  let loading = $state<Record<McpAgent, number>>({ claude: 0, codex: 0 });      // скільки читань триває
  let busy = $state(false);
  let form = $state<Form | null>(null);
  let ask = $state<{ def: ActionDef; run: () => void } | null>(null);
  let showPlugins = $state(false);

  const agents = $derived<McpAgent[]>([...(info.claude?.available ? ["claude" as const] : []), ...(info.codex?.available ? ["codex" as const] : [])]);
  const agent = $derived<McpAgent>(chosen && agents.includes(chosen) ? chosen : info.claude === undefined ? "claude" : (agents[0] ?? "claude"));
  const known = $derived(info.claude !== undefined && info.codex !== undefined);      // обох уже спитали
  const shown = $derived<McpInfo | null>(info[agent] ?? null);      // сервери вибраного агента
  const error = $derived(errors[agent] || (info[agent] === undefined ? errors.claude || errors.codex : ""));
  const own = $derived(shown?.servers.filter((s) => s.scope !== "plugin") ?? []);
  const plugins = $derived(shown?.servers.filter((s) => s.scope === "plugin") ?? []);
  const signing = (who: McpAgent) => !!info[who]?.servers.some((s) => s.login && !s.login.done);
  const waiting = $derived(signing("claude") || signing("codex"));

  const PRESETS: { title: string; fill: Partial<Form> }[] = [
    { title: "GitHub", fill: { name: "github", transport: "http", url: "https://api.githubcopilot.com/mcp/" } },
    { title: "Jira / Confluence", fill: { name: "atlassian", transport: "http", url: "https://mcp.atlassian.com/v2/mcp" } },
    { title: "Znimok", fill: { name: "znimok", transport: "stdio", command: "%LOCALAPPDATA%\\Programs\\Znimok\\znimok.exe", args: "mcp" } },
  ];

  function health(s: McpServer): Health {
    return s.state === "ok" ? "ok" : s.state === "fail" ? "crit" : s.state === "auth" || s.state === "pending" ? "warn" : "unknown";
  }
  function stateName(s: McpServer): string {
    if (s.login && !s.login.done) return t("Вхід: завершіть його в браузері на комп'ютері");
    return ({
      ok: t("З'єднано"), auth: t("Потрібен вхід"), fail: t("Не з'єднується"), off: s.status === "Disabled" ? t("Вимкнено") : t("Не налаштовано"), unknown: t("Не перевірено"),
      pending: t("Чекає схвалення в Claude Code"),
    } as Record<string, string>)[s.state] ?? s.status;
  }
  function scopeName(scope: string | null): string {
    return ({ user: t("усі проєкти"), local: t("лише цей проєкт"), project: t("файл проєкту"), plugin: t("плагін") } as Record<string, string>)[scope ?? ""] ?? "";
  }
  function when(ts: number): string {
    return new Date(ts * 1000).toLocaleTimeString(locale(), { hour: "2-digit", minute: "2-digit" });
  }

  const BOTH = ["claude", "codex"] as const;
  let asked: Record<McpAgent, number> = { claude: 0, codex: 0 };
  async function load(who: McpAgent, refresh = false) {
    if (!core.online) return;
    const n = ++asked[who];
    loading[who]++;
    try {
      if (info[who] === undefined) {      // спершу — що записано: стану самих серверів можна чекати й хвилину
        const first = await mcpList(who, "quick").catch(() => undefined);
        if (first !== undefined && n === asked[who]) info[who] = first;
      }
      const got = await mcpList(who, refresh ? "refresh" : "");
      if (n === asked[who]) { info[who] = got; errors[who] = ""; }      // повільна стара відповідь не заступає новішої
    } catch (e) {
      if (n === asked[who]) errors[who] = why(e, t("Ядро не відповіло."));
    } finally {
      loading[who]--;
    }
  }
  async function act(fn: () => Promise<McpLists>, done?: string) {
    ask = null;
    busy = true;
    try {
      const got = await fn();
      for (const who of BOTH) if (got[who]) {
        info[who] = got[who];
        load(who);      // стан самих серверів — слідом: на нього можна чекати й хвилину
      }
      if (done) toast(true, done);
      return true;
    } catch (e) {
      toast(false, why(e, t("Ядро не відповіло.")));
      for (const who of BOTH) load(who);      // могло вдатися наполовину
      return false;
    } finally {
      busy = false;
    }
  }

  function blank(): Form {
    return { agent: agents.length > 1 ? "both" : agent, edit: null, name: "", transport: "stdio", scope: "user", command: "", args: "", url: "", env: [], headers: [],
             argsHidden: false, urlHidden: false };
  }
  function startEdit(s: McpServer) {
    form = {
      agent, edit: s.name, name: s.name, transport: s.transport, scope: s.scope ?? "user", command: s.command,
      args: s.args_hidden ? "" : s.args.join("\n"), url: s.url_hidden ? "" : s.url,
      env: s.env.map((k) => ({ k, v: "", kept: true })), headers: s.headers.map((k) => ({ k, v: "", kept: true })),
      argsHidden: !!s.args_hidden, urlHidden: !!s.url_hidden,
    };
  }
  function pairs(list: Pair[]): Record<string, string> {
    return Object.fromEntries(list.filter((p) => p.k.trim()).map((p) => [p.k.trim(), p.v]));
  }
  async function save() {
    if (!form) return;
    const f = form;
    const stdio = f.transport === "stdio";
    const args = f.args.split("\n").map((a) => a.trim()).filter(Boolean);
    const body: Record<string, unknown> = { transport: f.transport };
    if (stdio) {
      body.command = f.command;
      if (!(f.edit && f.argsHidden && !args.length)) body.args = args;
      body.env = pairs(f.env);
    } else {
      if (!(f.edit && f.urlHidden && !f.url.trim())) body.url = f.url.trim();
      body.headers = pairs(f.headers);
    }
    const ok = f.edit
      ? await act(() => mcpAction(f.agent as McpAgent, f.edit!, { update: body }), t("Сервер змінено. Сесії побачать це після перезапуску."))
      : await act(() => mcpAdd(f.agent, { ...body, name: f.name.trim(), scope: f.agent === "claude" ? f.scope : "user" }), t("Сервер додано. Сесії побачать його після перезапуску."));
    if (ok) {
      if (f.agent !== "both") chosen = f.agent;
      form = null;
    }
  }
  function remove(s: McpServer) {
    const who = agent;
    ask = {
      def: { id: "mcp.remove", title: t("Вилучити сервер MCP"), target: s.name, risk: "confirm", running: false,
             summary: t("Запис зникне з конфігурації {cli} — і для сесій поза Mozok теж. Збережені в ньому ключі буде втрачено.", { cli: cli(agent) }) },
      run: () => act(() => mcpAction(who, s.name, { remove: true }), t("Сервер вилучено.")),
    };
  }
  function login(s: McpServer) {
    const who = agent;
    ask = {
      def: { id: "mcp.login", title: t("Увійти на сервер"), target: s.name, risk: "confirm", running: false,
             summary: t("На комп'ютері з Mozok відкриється сторінка входу в браузері. Завершіть вхід там протягом 5 хвилин.") },
      run: () => act(() => mcpAction(who, s.name, { login: true })),
    };
  }
  const valid = $derived(!!form && (form.edit !== null || /^[A-Za-z0-9_-]{1,64}$/.test(form.name.trim()))
    && (form.transport === "stdio" ? !!form.command.trim() : (!!form.url.trim() || (form.edit !== null && form.urlHidden))));

  // Поки триває вхід — перечитувати частіше: результат приходить із браузера.
  $effect(() => {
    if (!waiting) return;
    const timer = setInterval(() => { for (const who of BOTH) if (signing(who) && !loading[who]) load(who); }, 3000);
    return () => clearInterval(timer);
  });
  let begun: Record<string, number> = {};      // входи, які тут бачили незавершеними
  $effect(() => {
    for (const [key, s] of BOTH.flatMap((who) => (info[who]?.servers ?? []).map((s) => [who + ":" + s.name, s] as const))) {
      if (!s.login) continue;
      if (!s.login.done) { begun[key] = s.login.started; continue; }
      if (begun[key] === s.login.started) {
        delete begun[key];
        toast(!!s.login.ok, s.login.ok ? t("Вхід на «{n}» виконано.", { n: s.name }) : t("Вхід на «{n}» не вдався: {e}", { n: s.name, e: s.login.text }));
      }
    }
  });

  onMount(() => { for (const who of BOTH) load(who); });
</script>

{#snippet row(s: McpServer)}
  <div class="srv">
    <Dot state={health(s)} size="s" />
    <div class="what">
      <span class="name"><strong>{s.name}</strong>
        <span class="muted tag">{s.transport === "stdio" ? t("програма") : s.transport.toUpperCase()}{#if scopeName(s.scope)}{" · " + scopeName(s.scope)}{/if}</span>
      </span>
      <span class="muted target selectable" title={s.target}>{s.target || "—"}</span>
      {#if s.env.length || s.headers.length}
        <span class="muted keys">{s.env.length ? t("Змінні") : t("Заголовки")}: {[...s.env, ...s.headers].join(", ")}</span>
      {/if}
    </div>
    <span class={["state", s.state]}>{stateName(s)}</span>
    {#if canAct}
      <div class="acts">
        {#if s.can_login && s.state !== "ok"}
          <Button busy={busy || !!(s.login && !s.login.done)} onclick={() => login(s)}>{t("Увійти")}</Button>
        {:else if s.can_login && s.scope !== "plugin"}
          <Button kind="ghost" {busy} onclick={() => act(() => mcpAction(agent, s.name, { logout: true }), t("Вихід виконано."))}>{t("Вийти")}</Button>
        {/if}
        {#if s.editable}<Button kind="ghost" {busy} onclick={() => startEdit(s)}>{t("Змінити")}</Button>{/if}
        {#if s.removable}<Button kind="ghost" {busy} onclick={() => remove(s)}>{t("Вилучити")}</Button>{/if}
      </div>
    {/if}
  </div>
{/snippet}

{#snippet pairRows(list: Pair[], keyHint: string)}
  {#each list as p, i (i)}
    <div class="pair">
      <input type="text" bind:value={p.k} placeholder={keyHint} readonly={p.kept} spellcheck="false" autocomplete="off" />
      <input type="password" bind:value={p.v} placeholder={p.kept ? t("без змін") : t("значення")} spellcheck="false" autocomplete="off" />
      <button class="x" onclick={() => list.splice(i, 1)} aria-label={t("Прибрати")} title={t("Прибрати")}>×</button>
    </div>
  {/each}
  <button class="more" onclick={() => list.push({ k: "", v: "", kept: false })}>+ {t("додати")}</button>
{/snippet}

<article class="card glass-2 box">
  <header>
    <div class="grow">
      <h3>{t("Сервери MCP")}</h3>
      <p class="muted small">
        {t("Інструменти для агентів: знімки екрана, Jira, GitHub тощо. Набір спільний із сесіями {cli} поза Mozok.", { cli: cli(agent) })}
        {#if shown?.checked}{t("Перевірено о {t}.", { t: when(shown.checked) })}{/if}
      </p>
    </div>
    <Button kind="ghost" busy={!!loading[agent]} onclick={() => load(agent, true)}>{t("Перевірити")}</Button>
    {#if canAct && !form && agents.length}<Button kind="accent" onclick={() => (form = blank())}>{t("Додати сервер")}</Button>{/if}
  </header>

  {#if agents.length > 1 && !form}
    <div><Seg value={agent} options={agents.map((a) => [a, cli(a)] as const)} label={t("Чиї сервери показувати")} onchange={(v) => (chosen = v)} /></div>
  {/if}
  {#if error || shown?.error}<p class="err">{error || shown?.error}</p>{/if}
  {#if shown?.note && !shown.error}<p class="muted">{shown.note}</p>{/if}
  {#if shown?.own_login === false && own.some((s) => s.state === "auth")}
    <p class="muted">{t("{cli} працює під окремим користувачем, тож увійти на сервер через браузер звідси не можна. Додайте ключ сервера заголовком.", { cli: cli(agent) })}</p>
  {/if}
  {#if known && !agents.length && !error}
    <p class="muted">{t("На цьому комп'ютері немає ні Claude Code, ні Codex.")}</p>
  {:else if !shown && !error}
    <p class="muted">{t("Перевіряю з'єднання із серверами…")}</p>
  {/if}

  {#if form}
    <div class="form" transition:slide={{ duration: prefs.motion ? 180 : 0 }}>
      <h4>{form.edit ? t("Зміна сервера «{n}»", { n: form.edit }) : t("Новий сервер")}</h4>
      {#if !form.edit}
        <div class="field"><span>{t("Заготовки")}</span>
          <div class="chips">
            {#each PRESETS as p (p.title)}
              <button class="chip" onclick={() => (form = { ...blank(), agent: form!.agent, ...p.fill })}>{p.title}</button>
            {/each}
          </div>
        </div>
        {#if agents.length > 1}
          <div class="field"><span>{t("Для кого")}</span>
            <div class="chips">
              {#each [["both", t("обидва агенти")], ["claude", "Claude Code"], ["codex", "Codex"]] as const as [v, label] (v)}
                <button class={["chip", { on: form.agent === v }]} onclick={() => { form!.agent = v; if (v !== "claude" && form!.transport === "sse") form!.transport = "http"; }}>{label}</button>
              {/each}
            </div>
          </div>
        {/if}
        <label class="field"><span>{t("Назва")}</span>
          <input type="text" bind:value={form.name} maxlength="64" spellcheck="false" autocomplete="off" placeholder="github" />
        </label>
        <div class="field"><span>{t("Тип")}</span>
          <div class="chips">
            {#each [["stdio", t("Програма на цьому комп'ютері")], ["http", "HTTP"], ...(form.agent === "claude" ? [["sse", "SSE"]] : [])] as [v, label] (v)}
              <button class={["chip", { on: form.transport === v }]} onclick={() => (form!.transport = v)}>{label}</button>
            {/each}
          </div>
        </div>
        {#if form.agent === "claude"}<div class="field"><span>{t("Доступний")}</span>
          <div class="chips">
            <button class={["chip", { on: form.scope === "user" }]} onclick={() => (form!.scope = "user")}>{t("в усіх проєктах")}</button>
            <button class={["chip", { on: form.scope === "local" }]} onclick={() => (form!.scope = "local")} title={info.claude?.cwd}>{t("лише в цьому проєкті")}</button>
          </div>
        </div>{/if}
      {/if}
      {#if form.transport === "stdio"}
        <label class="field"><span>{t("Команда")}</span>
          <input type="text" bind:value={form.command} spellcheck="false" autocomplete="off" placeholder="npx" />
        </label>
        <label class="field top"><span>{t("Аргументи")}<span class="muted hint">{form.argsHidden ? t("містять приховане значення; порожнє поле — лишити як є") : t("по одному в рядку")}</span></span>
          <textarea bind:value={form.args} rows="3" spellcheck="false"></textarea>
        </label>
        <div class="field top"><span>{t("Змінні середовища")}<span class="muted hint">{t("ключі й токени сервера")}</span></span>
          <div class="pairs">{@render pairRows(form.env, "API_KEY")}</div>
        </div>
      {:else}
        <label class="field"><span>{t("Адреса")}{#if form.urlHidden}<span class="muted hint">{t("містить приховане значення; порожнє поле — лишити як є")}</span>{/if}</span>
          <input type="text" bind:value={form.url} spellcheck="false" autocomplete="off" placeholder="https://example.com/mcp" />
        </label>
        <div class="field top"><span>{t("Заголовки")}<span class="muted hint">{t("якщо сервер не має входу через браузер")}</span></span>
          <div class="pairs">{@render pairRows(form.headers, "Authorization")}</div>
        </div>
      {/if}
      <div class="row">
        <p class="muted small grow">{form.agent === "both" ? t("Значення ключів зберігають Claude Code і Codex, кожен у своїй конфігурації; Mozok їх потім не показує.") : t("Значення ключів зберігає {cli} у своїй конфігурації; Mozok їх потім не показує.", { cli: cli(form.agent) })}</p>
        <Button kind="ghost" onclick={() => (form = null)}>{t("Скасувати")}</Button>
        <Button kind="accent" {busy} disabled={!valid} onclick={save}>{form.edit ? t("Зберегти") : t("Додати")}</Button>
      </div>
    </div>
  {/if}

  {#if shown?.available && !shown.error}
    <div class="list">
      {#each own as s (s.name)}{@render row(s)}{/each}
      {#if own.length === 0}<p class="muted">{t("Власних серверів ще немає.")}</p>{/if}
    </div>
    {#if plugins.length}
      <button class="fold" onclick={() => (showPlugins = !showPlugins)} aria-expanded={showPlugins}>
        {t("Сервери плагінів {cli}", { cli: cli(agent) })} · {plugins.length} <span class="muted">{showPlugins ? "▾" : "▸"}</span>
      </button>
      {#if showPlugins}
        <div class="list" transition:slide={{ duration: prefs.motion ? 180 : 0 }}>
          {#each plugins as s (s.name)}{@render row(s)}{/each}
        </div>
      {/if}
    {/if}
  {/if}
</article>

{#if ask}
  <Dialog action={ask.def} onconfirm={() => ask?.run()} oncancel={() => (ask = null)} />
{/if}

<style>
  .box { border-radius: var(--r-m); padding: var(--s4); display: grid; gap: var(--s3); }
  header, .row { display: flex; align-items: center; gap: var(--s2); }
  .grow { flex: 1; min-width: 0; }
  h3 { font-size: var(--f-m); font-weight: 600; }
  h4 { font-size: var(--f-s); font-weight: 600; }
  .small { font-size: var(--f-xs); }
  .err { color: var(--crit); }

  .list { display: grid; }
  .srv { display: flex; align-items: center; gap: var(--s3); padding: var(--s3) 0; border-top: 1px solid var(--line); }
  .what { flex: 1; min-width: 0; display: grid; gap: 1px; }
  .name { display: flex; align-items: baseline; gap: var(--s2); flex-wrap: wrap; }
  .tag, .keys { font-size: var(--f-xs); }
  .target { font-family: "Cascadia Mono", Consolas, monospace; font-size: var(--f-xs); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .state { font-size: var(--f-xs); color: var(--muted); white-space: nowrap; }
  .state.ok { color: var(--text); }
  .state.fail { color: var(--crit); }
  .acts { display: flex; gap: var(--s1); }
  .fold { border: 0; background: none; color: var(--text); text-align: left; padding: var(--s2) 0; font-size: var(--f-s); border-top: 1px solid var(--line); }

  .form { display: grid; gap: var(--s3); padding: var(--s4); border-radius: var(--r-s); background: var(--hover); }
  .field { display: flex; align-items: center; justify-content: space-between; gap: var(--s4); min-height: 32px; }
  .field.top { align-items: flex-start; }
  .hint { display: block; font-size: var(--f-xs); }
  .chips { display: flex; gap: var(--s2); flex-wrap: wrap; justify-content: flex-end; }
  .chip {
    min-height: 30px; padding: 0 var(--s3); border: 0; border-radius: 999px; background: rgb(var(--surface) / 0.6);
    color: var(--muted); box-shadow: inset 0 0 0 1px var(--line); font-size: var(--f-s);
  }
  .chip:hover { color: var(--text); }
  .chip.on { color: var(--text); box-shadow: inset 0 0 0 2px var(--accent); }
  input, textarea {
    width: min(440px, 60%); min-height: 32px; padding: var(--s1) var(--s4); border: 0; border-radius: 16px;
    background: rgb(var(--surface) / 0.6); color: var(--text); box-shadow: inset 0 0 0 1px var(--line);
    user-select: text; -webkit-user-select: text; font: inherit; font-size: var(--f-s);
  }
  textarea { padding: var(--s2) var(--s4); resize: vertical; font-family: "Cascadia Mono", Consolas, monospace; }
  input:focus, textarea:focus { outline: none; box-shadow: inset 0 0 0 2px var(--accent); }
  input::placeholder { color: var(--faint); }
  input[readonly] { color: var(--muted); }
  .pairs { width: min(440px, 60%); display: grid; gap: var(--s2); justify-items: start; }
  .pair { display: grid; grid-template-columns: 1fr 1.4fr 28px; gap: var(--s2); width: 100%; }
  .pair input { width: 100%; }
  .x, .more { border: 0; background: none; color: var(--muted); }
  .x { font-size: 18px; }
  .x:hover, .more:hover { color: var(--text); }
  .more { font-size: var(--f-xs); padding: 0; }

  @media (max-width: 760px) {
    .srv { flex-wrap: wrap; }
    .what { flex-basis: 70%; }
    .field { flex-direction: column; align-items: stretch; gap: var(--s1); }
    input, textarea, .pairs { width: 100%; }
    .chips { justify-content: flex-start; }
  }
</style>
