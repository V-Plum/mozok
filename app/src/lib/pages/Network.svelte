<script lang="ts">
  // Мережа (AH-181): інтернет, пристрої роутера, хто відпадає й чому. Показуємо лише те, що цей роутер уміє.
  import { onMount, tick } from "svelte";
  import { slide } from "svelte/transition";
  import { core, isWeb, remote, network, networkClient, networkIgnore, networkReconnect, networkRestart, why } from "$lib/core.svelte";
  import { locale, t } from "$lib/i18n.svelte";
  import { prefs } from "$lib/prefs.svelte";
  import type { ActionDef, NetClient, NetDevice, NetDiagnosis, NetEvent, NetInfo, NetRouter } from "$lib/types";
  import Button from "$lib/ui/Button.svelte";
  import Dialog from "$lib/ui/Dialog.svelte";
  import Dot from "$lib/ui/Dot.svelte";
  import SecurityCard from "$lib/ui/SecurityCard.svelte";
  import Seg from "$lib/ui/Seg.svelte";

  let { toast, onsetup }: { toast: (ok: boolean, text: string) => void; onsetup: () => void } = $props();

  let info = $state<NetInfo | null>(null);
  let failed = $state("");
  let query = $state("");
  let only = $state<"all" | "wifi" | "wired">("all");
  let all = $state(false);
  let openId = $state<string | null>(null); // «t:mac» — у переліку проблемних, «c:mac» — серед клієнтів
  let diag = $state<NetDiagnosis | null>(null);
  let diagError = $state("");
  let busy = $state<Record<string, boolean>>({});
  let ask = $state<{ def: ActionDef; go: () => void } | null>(null);
  const FIRST = 12;
  // «Ігнорувати» (AH-245): обриви пристрою, що їх власник назвав звичайними, з поясненням для людей і агентів.
  let note = $state<{ id: string; text: string } | null>(null);     // відкрите поле пояснення
  let ignoredOpen = $state(false);
  const canAct = $derived(!isWeb || !!core.web.can_act);
  const ignored = $derived(info?.ignored ?? []);
  const lastNote: Record<string, string> = {};      // пояснення щойно повернутого пристрою — щоб не набирати знову
  let opener: HTMLElement | null = null;            // кнопка, що відкрила поле: туди повертається фокус
  function noteToggle(e: MouseEvent, id: string, text: string) {
    opener = (e.currentTarget as HTMLElement | null) ?? null;
    note = note?.id === id ? null : { id, text };
  }
  function noteClose() {
    note = null;
    const el = opener;
    opener = null;
    tick().then(() => { if (el?.isConnected) el.focus(); });
  }
  async function setIgnored(id: string, on: boolean, text = "") {
    busy["i:" + id] = true;
    try {
      if (!on) lastNote[id] = ignored.find((x) => x.id === id)?.comment ?? "";
      const got = await networkIgnore(id, on, text);
      loads++;                                      // оновлення, що стартувало раніше, вже застаріле
      info = { ...got, features: info?.features };
      if (on) { noteClose(); ignoredOpen = true; if (openId === "t:" + id) openId = null; }
      toast(true, on ? t("Більше не вважається проблемою.") : t("Знову під наглядом."));
    } catch (e) {
      toast(false, why(e, t("Ядро не відповіло.")));
    } finally {
      busy["i:" + id] = false;
    }
  }
  const focusNow = (el: HTMLInputElement) => { el.focus(); el.select(); };

  const names = $derived(Object.fromEntries((info?.routers ?? []).flatMap((r) => r.devices.map((d) => [d.id, d.name]))));
  const clients = $derived((info?.routers ?? []).flatMap((r) => r.clients.map((c) => ({ ...c, router: r }))));
  const shown = $derived.by(() => {
    const q = query.trim().toLowerCase();
    return clients
      .filter((c) => (only === "all" || c.wired === (only === "wired")) && (!q || [c.name, c.ip, c.id, c.vendor, names[c.device ?? ""]].some((x) => x?.toLowerCase().includes(q))))
      .sort((a, b) => a.name.localeCompare(b.name, locale()));
  });
  const visible = $derived(all || query.trim() ? shown : shown.slice(0, FIRST));

  function span(sec: number | null | undefined): string {
    if (sec == null) return "";
    const m = Math.floor(sec / 60), h = Math.floor(m / 60);
    return h >= 48 ? t("{n} дн.", { n: Math.floor(h / 24) }) : h ? t("{n} год", { n: h }) : t("{n} хв", { n: m });
  }
  function meta(c: NetClient): string {
    return [names[c.device ?? ""], c.wired ? (c.port ? t("порт {n}", { n: c.port }) : t("кабель")) : c.band ? t("{n} ГГц", { n: c.band }) : "Wi-Fi",
      c.signal != null && !c.wired ? `${c.signal} dBm` : "", c.ip].filter(Boolean).join(" · ");
  }
  function about(d: NetDevice): string {
    return [d.state === "offline" ? t("не на зв'язку") : d.state === "busy" ? t("оновлюється або налаштовується") : "",
      d.clients != null && d.kind !== "gateway" ? t("клієнтів: {n}", { n: d.clients }) : "", d.uptime ? t("працює {t}", { t: span(d.uptime) }) : ""].filter(Boolean).join(" · ");
  }
  const RANK = { gateway: 0, switch: 1, other: 2, ap: 3 };
  const sorted = (list: NetDevice[]) => [...list].sort((a, b) => RANK[a.kind] - RANK[b.kind] || a.name.localeCompare(b.name, locale()));
  function radio(r: NetDevice["radios"][number]): string {
    return [t("{n} ГГц", { n: r.band }), r.channel ? t("канал {n}", { n: r.channel }) : "", r.busy != null ? t("ефір зайнятий {n} %", { n: r.busy }) : "",
      r.min_signal != null ? t("поріг {n} dBm", { n: r.min_signal }) : ""].filter(Boolean).join(" · ");
  }
  function event(e: NetEvent): string {
    const what = e.kind === "disconnected" ? t("відключився") : e.kind === "connected" ? t("під'єднався") : e.kind === "roamed" ? t("перейшов на «{x}»", { x: e.to_name ?? "?" }) : t("подія");
    return [what, e.kind === "roamed" ? "" : e.device_name, e.signal != null ? `${e.signal} dBm` : ""].filter(Boolean).join(" · ");
  }
  const when = (iso: string) => new Date(iso).toLocaleString(locale(), { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
  const tone = (l: string) => (l === "cause" ? "crit" : l === "warn" ? "warn" : l === "ok" ? "ok" : "unknown") as "crit" | "warn" | "ok" | "unknown";

  let loads = 0;
  async function refresh() {
    if (!core.online) return;
    const mine = ++loads;
    try {
      const got = await network();
      if (mine !== loads) return;                   // поки читали, стан уже змінили звідси
      info = got;
      failed = "";
    } catch (e) {
      failed = why(e, t("Ядро не відповіло."));
    }
  }
  async function toggle(key: string) {
    if (openId === key) {
      openId = null;
      return;
    }
    openId = key;
    diag = null;
    diagError = "";
    try {
      const d = await networkClient(key.slice(2));
      if (openId === key) diag = d;
    } catch (e) {
      if (openId === key) diagError = why(e, t("Ядро не відповіло."));
    }
  }
  async function act(id: string, fn: () => Promise<string>) {
    ask = null;
    busy[id] = true;
    try {
      toast(true, await fn());
      setTimeout(refresh, 4000);
    } catch (e) {
      toast(false, why(e, t("Ядро не відповіло.")));
    } finally {
      busy[id] = false;
    }
  }
  function reconnect(c: NetClient) {
    ask = { go: () => act(c.id, () => networkReconnect(c.id)), def: { id: "net.client_reconnect", title: t("Перепідключити"), risk: "confirm", target: c.name, running: false,
      summary: t("З'єднання обірветься на кілька секунд, далі пристрій під'єднається сам.") } };
  }
  function restart(r: NetRouter, d: NetDevice) {
    ask = { go: () => act(d.id, () => networkRestart(r.id, d.id)), def: { id: "net.device_restart", title: t("Перезапустити"), risk: "dangerous", target: d.name, running: false,
      summary: d.kind === "ap" ? t("Клієнти цієї точки на кілька хвилин залишаться без Wi-Fi або перейдуть на сусідні.")
        : t("Усе, що під'єднано через цей пристрій або живиться від нього, на кілька хвилин вимкнеться: камери, замки, точки доступу, інтернет.") } };
  }
  const canReconnect = (id: string) => clients.some((c) => c.id === id && !c.wired && c.router.caps.includes("client_reconnect"));

  $effect(() => {
    void prefs.lang; // мову змінено — перечитати тексти від ядра
    refresh();
  });
  onMount(() => {
    const timer = setInterval(refresh, 30000);
    return () => clearInterval(timer);
  });
</script>

{#snippet details(id: string)}
  <div class="diag" transition:slide={{ duration: prefs.motion ? 180 : 0 }}>
    {#if diagError}<p class="error">{diagError}</p>
    {:else if !diag}<p class="muted">{t("Читаю журнал роутера…")}</p>
    {:else}
      {#if diag.ignored}
        <div class="finding"><Dot state="unknown" size="s" /><div class="it"><span>{t("Позначено «не проблема»")}</span><span class="muted selectable">{diag.ignored.comment || t("без пояснення")}</span></div></div>
      {/if}
      {#each diag.findings as f}
        <div class="finding"><Dot state={tone(f.level)} size="s" /><div class="it"><span class="selectable">{f.title}</span>{#if f.detail}<span class="muted selectable">{f.detail}</span>{/if}</div></div>
      {/each}
      {#if diag.events.length}
        <ul class="events">
          {#each diag.events.slice(0, 8) as e}<li><span class="muted num">{when(e.at)}</span><span>{event(e)}</span></li>{/each}
        </ul>
      {/if}
      <div class="foot">
        <span class="muted">{t("За {d} дн.: відключень {n}, переходів між точками {m}", { d: diag.days, n: diag.drops, m: diag.roams })}{#if diag.own_log}. {t("Роутер журналу не веде, тож обриви, коротші за дві хвилини, не видно.")}{/if}</span>
        {#if canReconnect(id) && (!isWeb || core.web.can_act)}<Button busy={busy[id]} onclick={() => reconnect(diag!.client)}>{t("Перепідключити")}</Button>{/if}
      </div>
    {/if}
  </div>
{/snippet}

{#snippet noteForm(id: string)}
  <form class="note" transition:slide={{ duration: prefs.motion ? 160 : 0 }} onsubmit={(e) => { e.preventDefault(); if (note) setIgnored(id, true, note.text); }}>
    <input type="text" bind:value={note!.text} maxlength="300" spellcheck="false" {@attach focusNow} aria-label={t("Пояснення")}
           placeholder={t("Чому це не проблема — наприклад, телевізор просто вимикають")} onkeydown={(e) => { if (e.key === "Escape") { e.stopPropagation(); noteClose(); } }} />
    <Button kind="accent" busy={busy["i:" + id]}>{t("Зберегти")}</Button>
    <Button kind="ghost" onclick={noteClose}>{t("Скасувати")}</Button>
  </form>
{/snippet}

{#if info === null}
  <p class="muted empty">{failed || (core.online ? t("Завантажую…") : t("Ядро не відповідає"))}</p>
{:else if !info.routers.length}
  <article class="card glass-2 rise">
    <h3>{t("Роутер не під'єднано")}</h3>
    <p class="muted">{t("Тут буде стан інтернету, точок доступу й комутаторів, список клієнтів і події мережі. Адресу роутера й ключ доступу вводять у «Налаштуваннях».")}</p>
    <div class="row"><Button kind="accent" onclick={onsetup}>{t("Під'єднати")}</Button></div>
  </article>
  <SecurityCard {toast} />
{:else}
  {#each info.routers as r (r.id)}
    <article class="card glass-2 rise">
      <h3>{r.name} <span class="muted num">{[r.model !== r.name ? r.model : "", r.version].filter(Boolean).join(" · ")}</span></h3>
      {#if r.error}<div class="finding"><Dot state="warn" size="s" /><span>{r.error}{#if r.at} {t("Дані нижче — станом на {t}.", { t: when(new Date(r.at * 1000).toISOString()) })}{/if}</span></div>{/if}
      <ul>
        {#each r.wan as w (w.id)}
          <li><div class="row"><Dot state={w.up ? "ok" : "warn"} size="s" />
            <div class="it"><span>{t("Інтернет: {x}", { x: w.name })}</span>
              <span class="muted num">{[w.up ? "" : t("не працює"), w.latency != null ? t("затримка {n} мс", { n: w.latency }) : "", w.availability != null ? t("доступність {n} %", { n: w.availability }) : ""].filter(Boolean).join(" · ")}</span></div></div></li>
        {/each}
      </ul>
    </article>
  {/each}

  <SecurityCard {toast} />

  <article class="card glass-2 rise" style:--i={1}>
    <h3>{t("Часто відпадають")}</h3>
    {#if info.trouble.length}
      <ul>
        {#each info.trouble as x (x.router + x.id)}
          <li><div class="row">
              <button class="row line" aria-expanded={openId === "t:" + x.id} onclick={() => toggle("t:" + x.id)}>
                <Dot state="warn" size="s" />
                <div class="it"><span>{x.name}</span><span class="muted num">{[x.online ? "" : t("зараз не під'єднаний"), x.drops ? t("обривів за добу: {n}", { n: x.drops }) : "", x.reason].filter(Boolean).join(" · ")}</span></div>
                <span class="muted more">{openId === "t:" + x.id ? t("Сховати") : t("Чому?")}</span>
              </button>
              {#if canAct}<button class="ghostb" aria-expanded={note?.id === x.id} onclick={(e) => noteToggle(e, x.id, lastNote[x.id] ?? "")}>{t("Ігнорувати")}</button>{/if}
            </div>
            {#if note?.id === x.id}{@render noteForm(x.id)}{/if}
            {#if openId === "t:" + x.id}{@render details(x.id)}{/if}</li>
        {/each}
      </ul>
    {:else}
      <p class="muted pad">{info.trouble_at ? t("За останню добу таких пристроїв немає.") : t("Журнал ще не прочитано.")}</p>
    {/if}
    {#if ignored.length}
      <div class="ign">
        <button class="row line" aria-expanded={ignoredOpen} onclick={() => (ignoredOpen = !ignoredOpen)}>
          <span class="muted it">{t("Ігноруються: {n}", { n: ignored.length })}</span>
          <span class="muted more">{ignoredOpen ? t("Сховати") : t("Показати")}</span>
        </button>
        {#if ignoredOpen}
          <ul transition:slide={{ duration: prefs.motion ? 180 : 0 }}>
            {#each ignored as x (x.id)}
              <li><div class="row">
                  <Dot state="unknown" size="s" />
                  <div class="it"><span>{x.name}</span>
                    <span class="selectable">{x.comment || t("без пояснення")}</span>
                    {#if x.at}<span class="muted num">{t("позначено {t}", { t: when(new Date(x.at * 1000).toISOString()) })}{#if x.by && x.by !== "ui"} · {x.by.startsWith("web:") ? x.by.slice(4) : x.by}{/if}</span>{/if}
                    <span class="muted num">{x.dropping ? [x.online === false ? t("зараз не під'єднаний") : "", t("обривів за добу: {n}", { n: x.drops })].filter(Boolean).join(" · ") : t("за останню добу не відпадав")}</span></div>
                  {#if canAct}
                    <button class="ghostb" aria-expanded={note?.id === x.id} onclick={(e) => noteToggle(e, x.id, x.comment)}>{t("Змінити")}</button>
                    <Button kind="ghost" busy={busy["i:" + x.id] && note?.id !== x.id} onclick={() => setIgnored(x.id, false)}>{t("Повернути")}</Button>
                  {/if}
                </div>
                {#if note?.id === x.id}{@render noteForm(x.id)}{/if}</li>
            {/each}
          </ul>
        {/if}
      </div>
    {/if}
  </article>

  {#each info.routers as r, n (r.id)}
    <article class="card glass-2 rise" style:--i={2}>
      <h3>{n || info.routers.length > 1 ? t("Пристрої мережі: {x}", { x: r.name }) : t("Пристрої мережі")}</h3>
      <ul>
        {#each sorted(r.devices) as d (d.id)}
          <li><div class="row"><Dot state={d.state === "online" ? "ok" : d.state === "busy" ? "unknown" : "warn"} size="s" />
            <div class="it"><span class="selectable">{d.name}{#if d.update}<span class="tag">{t("є прошивка {v}", { v: d.update })}</span>{/if}</span>
              <span class="muted num">{about(d)}</span>
              {#each d.radios as x (x.band)}<span class={["num", (x.busy ?? 0) >= 60 ? "hot" : "muted"]}>{radio(x)}</span>{/each}</div>
            {#if !remote() && r.caps.includes("device_restart") && d.kind !== "gateway"}
              <Button kind="ghost" busy={busy[d.id]} disabled={d.state !== "online"} onclick={() => restart(r, d)}>{t("Перезапустити")}</Button>
            {/if}</div></li>
        {/each}
      </ul>
    </article>
  {/each}

  <article class="card glass-2 rise" style:--i={3}>
    <div class="head">
      <h3>{t("Клієнтів: {n}", { n: clients.length })}</h3>
      <Seg bind:value={only} label={t("Клієнти")} options={[["all", t("Усі")], ["wifi", "Wi-Fi"], ["wired", t("Кабель")]]} />
      <input type="search" bind:value={query} placeholder={t("Назва, IP, MAC або точка")} aria-label={t("Пошук клієнта")} spellcheck="false" />
    </div>
    <ul>
      {#each visible as c (c.router.id + c.id)}
        <li><button class="row line" aria-expanded={openId === "c:" + c.id} onclick={() => toggle("c:" + c.id)}>
            <div class="it"><span>{c.name}</span><span class="muted num">{meta(c)}</span></div>
            <span class="muted more">{openId === "c:" + c.id ? t("Сховати") : t("Розібрати")}</span>
          </button>
          {#if openId === "c:" + c.id}{@render details(c.id)}{/if}</li>
      {:else}
        <li class="muted">{t("Нічого не знайдено")}</li>
      {/each}
    </ul>
    {#if visible.length < shown.length}<div class="tail"><Button kind="ghost" onclick={() => (all = true)}>{t("Показати всі ({n})", { n: shown.length })}</Button></div>{/if}
  </article>
{/if}

{#if ask}<Dialog action={ask.def} onconfirm={ask.go} oncancel={() => (ask = null)} />{/if}

<style>
  .card { border-radius: var(--r-m); padding: var(--s4) var(--s4) var(--s2); }
  h3 { margin: 0 0 var(--s2); font-size: var(--f-m); font-weight: 600; }
  h3 .muted { font-weight: 400; font-size: var(--f-xs); }
  ul { list-style: none; margin: 0; padding: 0; }
  li { padding: var(--s2) 0; }
  li + li { box-shadow: inset 0 1px 0 var(--line); }
  .row { display: flex; align-items: center; gap: var(--s3); min-height: 32px; }
  .line { width: 100%; padding: 0; border: 0; background: none; color: inherit; font: inherit; text-align: start; }
  .line:hover .more { color: var(--text); }
  .more { flex: none; font-size: var(--f-xs); }
  .it { flex: 1; display: grid; min-width: 0; gap: 1px; }
  .it > * { overflow-wrap: anywhere; }
  .it > :not(:first-child) { font-size: var(--f-xs); }
  .hot { color: var(--warn); }
  .tag { margin-inline-start: var(--s2); padding: 1px var(--s2); border-radius: 999px; background: var(--hover); color: var(--muted); font-size: var(--f-xs); }
  .diag { display: grid; gap: var(--s2); padding: var(--s3) var(--s4); margin: var(--s2) 0; border-radius: var(--r-s); background: rgb(var(--base) / 0.55); }
  .finding { display: flex; align-items: baseline; gap: var(--s3); }
  .events { font-size: var(--f-xs); }
  .events li { display: flex; gap: var(--s3); padding: 2px 0; box-shadow: none; }
  .events .num { flex: none; min-width: 104px; }
  .foot { display: flex; align-items: center; justify-content: space-between; gap: var(--s3); font-size: var(--f-xs); flex-wrap: wrap; }
  .head { display: flex; align-items: center; gap: var(--s3); flex-wrap: wrap; margin-bottom: var(--s2); }
  .head h3 { margin: 0; flex: 1; white-space: nowrap; }
  .tail { display: flex; justify-content: center; }
  .row > .line { flex: 1; min-width: 0; width: auto; }
  .note { display: flex; align-items: center; gap: var(--s2); flex-wrap: wrap; padding: var(--s2) 0 var(--s1); }
  .note input { flex: 1 1 260px; width: auto; }
  .ign { box-shadow: inset 0 1px 0 var(--line); padding: var(--s2) 0; }
  .ign ul { padding-top: var(--s1); }
  .ghostb { flex: none; min-height: 32px; padding: var(--s1) var(--s4); border: 0; border-radius: 999px; background: none; color: var(--muted); font: inherit; white-space: nowrap; }
  .ghostb:hover, .ghostb[aria-expanded="true"] { background: var(--hover); color: var(--text); }
  .pad { padding-bottom: var(--s2); }
  .empty { padding: var(--s5); }
  .error { color: var(--crit); }
  @media (max-width: 760px) { .row:not(.line) { flex-wrap: wrap; justify-content: flex-end; } .row:not(.line) .it { flex: 1 1 calc(100% - 40px); } }
  input {
    width: min(260px, 100%); min-height: 32px; padding: var(--s1) var(--s4); border: 0; border-radius: 999px;
    background: var(--hover); color: var(--text); box-shadow: inset 0 0 0 1px var(--line); font: inherit; user-select: text; -webkit-user-select: text;
  }
  input:focus { outline: none; box-shadow: inset 0 0 0 2px var(--accent); }
  input::placeholder { color: var(--faint); }
</style>
