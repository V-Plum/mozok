<script lang="ts">
  // Оновлення й перезапуски (AH-158): що встановлено й що доступно в Home Assistant, контрольований прогін
  // (знімок стану → вікно тиші → дія → очікування → порівняння) і його звіт.
  import { onMount } from "svelte";
  import { slide } from "svelte/transition";
  import { core, isWeb, opAsk, ops as loadOps, opStart, opsTargets, updateNotes, updateReview, updates as loadUpdates, why } from "$lib/core.svelte";
  import { locale, N, t } from "$lib/i18n.svelte";
  import { prefs } from "$lib/prefs.svelte";
  import type { ActionDef, OpPlan, OpReport, OpRequest, OpRun, OpsInfo, OpsTargets, UpdateItem, UpdateReview, UpdatesInfo } from "$lib/types";
  import Button from "$lib/ui/Button.svelte";
  import Dialog from "$lib/ui/Dialog.svelte";
  import Dot from "$lib/ui/Dot.svelte";
  import Ring from "$lib/ui/charts/Ring.svelte";

  let { toast, onsetup, onchat }: { toast: (ok: boolean, text: string) => void; onsetup: () => void; onchat: (id: string) => void } = $props();

  let info = $state<UpdatesInfo | null>(null);
  let notes = $state<Record<string, string>>({}); // відкриті примітки
  let reviewing = $state(""); // оновлення, для якого зараз відкривається розмова з агентом
  let busy = $state(false);
  let rest = $state<"" | "software" | "firmware">("");
  let ops = $state<OpsInfo | null>(null);
  let targets = $state<OpsTargets | null>(null);
  let ask = $state<{ def: ActionDef; run: () => void } | null>(null);
  let planning = $state(""); // кнопка, для якої зараз питаємо план у ядра
  let addon = $state("");
  let entry = $state("");
  let filter = $state("");
  let history = $state(false);
  let wasRunning = "";

  const canAct = $derived(!isWeb || core.web.can_act);
  const canAgents = $derived((!isWeb || core.web.level === "full") && core.features?.agents !== false && !core.features?.demo); // розбір приміток — це хід агента (AH-257)
  const current = $derived(ops?.current ?? null);
  const shown = $derived(ops?.current ?? ops?.runs[0] ?? null);
  const older = $derived((ops?.runs ?? []).slice(1));
  const entries = $derived.by(() => {
    const q = filter.trim().toLowerCase();
    const all = targets?.entries ?? [];
    return q ? all.filter((e) => (e.domain + " " + e.title).toLowerCase().includes(q)) : all;
  });

  const share = $derived((["system", "software", "firmware"] as const).map((k) => {
    const all = (info?.items ?? []).filter((x) => x.kind === k), stale = all.filter((x) => x.available).length;
    return { k, total: all.length, stale, busy: all.some((x) => x.in_progress),
      title: k === "system" ? t("Система") : k === "software" ? t("Додатки й інтеграції") : t("Прошивки пристроїв") };
  }).filter((x) => x.total));
  const system = $derived((info?.items ?? []).filter((x) => x.kind === "system"));
  const pending = $derived((info?.items ?? []).filter((x) => x.available && x.kind !== "system"));
  const software = $derived((info?.items ?? []).filter((x) => !x.available && x.kind === "software"));
  const firmware = $derived((info?.items ?? []).filter((x) => !x.available && x.kind === "firmware"));

  function clock(ts: number): string {
    return new Date(ts * 1000).toLocaleTimeString(locale(), { hour: "2-digit", minute: "2-digit" });
  }
  function versions(x: UpdateItem): string {
    if (x.unavailable) return t("недоступно");
    if (x.available) return `${x.installed ?? "?"} → ${x.latest ?? "?"}`;
    return x.installed ?? "";
  }
  function flags(x: UpdateItem): string {
    const f = [];
    if (x.in_progress) f.push(x.percent != null ? t("оновлюється, {n} %", { n: x.percent }) : t("оновлюється"));
    if (x.auto) f.push(t("оновлюється саме"));
    if (x.skipped) f.push(t("пропущено {v}", { v: x.skipped }));
    if (x.available && x.restart_after) f.push(t("після оновлення потрібен перезапуск Home Assistant"));
    return f.join(" · ");
  }
  function stamp(ts: number): string {
    return new Date(ts * 1000).toLocaleString(locale(), { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
  }
  function took(r: OpRun): string {
    const s = Math.max(0, Math.round((r.finished ?? Date.now() / 1000) - r.started));
    return s < 90 ? t("{n} с", { n: s }) : t("{n} хв", { n: Math.round(s / 60) });
  }
  function opTitle(x: { op: string; kind: string }): string {
    if (x.op === "update") return t("Оновити");
    return ({ core: t("Перезапустити Home Assistant"), host: t("Перезавантажити хост Home Assistant"), addon: t("Перезапустити додаток"),
      entry: t("Перезавантажити інтеграцію"), pc: isWeb ? t("Перезапустити комп'ютер із Mozok") : t("Перезапустити цей комп'ютер") } as Record<string, string>)[x.kind] ?? x.kind;
  }
  function stepTitle(id: string): string {
    return ({ snapshot: t("Знімок стану до"), check: t("Перевірка конфігурації"), quiet: t("Вікно тиші"), act: t("Дія"), wait: t("Очікування"),
      settle: t("Стабілізація"), compare: t("Порівняння «до» й «після»") } as Record<string, string>)[id] ?? id;
  }
  function about(p: OpPlan): string {
    const flow = t("Mozok зніме стан дому, виконає дію, дочекається, поки все підніметься, і порівняє стан «до» й «після».");
    if (p.op === "update") {
      const v = `${p.from ?? "?"} → ${p.to ?? "?"}. `;
      const down = p.kind === "software" ? "" : " " + (p.kind === "os" ? t("Після оновлення перезавантажиться вся машина Home Assistant з усіма додатками.") + " " : "")
        + t("Home Assistant буде недоступний кілька хвилин; сповіщення про це на цей час вимкнуться.");
      const after = p.restart_after ? " " + t("Нова версія запрацює лише після перезапуску Home Assistant: Mozok покаже, що він чекає, а перезапустите ви самі, коли буде зручно.") : "";
      return v + flow + (p.backup ? " " + t("Перед оновленням Home Assistant зробить власну резервну копію.") : "") + after + down;
    }
    if (p.kind === "core") return t("Спершу перевірка конфігурації: з помилками перезапуск не почнеться.") + " " + flow + " " + t("Home Assistant буде недоступний кілька хвилин; сповіщення про це на цей час вимкнуться.");
    if (p.kind === "host") return t("Перезавантажиться вся машина Home Assistant з усіма додатками: Zigbee, камери й автоматизації стануть на кілька хвилин.") + " " + flow;
    if (p.kind === "addon") return t("Додаток зупиниться й запуститься знову; те, що від нього залежить, на цей час не працюватиме.") + " " + flow;
    if (p.kind === "entry") return t("Інтеграція вивантажиться й завантажиться знову; її сутності на мить стануть недоступними.") + " " + flow;
    if (isWeb) return t("Перезавантажиться комп'ютер, на якому працює Mozok (не той, за яким ви зараз): оновлення Windows, вікно тиші, перезавантаження. Mozok, помічник і вкладки агентів закриються й піднімуться самі; ця сторінка на кілька хвилин втратить зв'язок.");
    return t("Запуститься плановий перезапуск цього комп'ютера: оновлення Windows, вікно тиші, перезавантаження. Mozok, помічник і вкладки агентів закриються й піднімуться самі.");
  }
  async function refreshOps() {
    if (!core.online) return;
    try {
      ops = await loadOps();
      const now = ops.current?.id ?? "";
      if (wasRunning && !now) {
        const r = ops.runs.find((x) => x.id === wasRunning);
        if (r) toast(r.state === "done" || r.state === "warn", r.result);
        await refresh(true, true);
        // Оновили сторонню інтеграцію — одразу сказати, що справа не закінчена.
        if (r?.op === "update" && (r.state === "done" || r.state === "warn") && info?.restart?.needed) toast(true, t("Home Assistant чекає на перезапуск: оновлене запрацює після нього."));
      }
      wasRunning = now;
    } catch {}
  }
  async function request(key: string, req: OpRequest) {
    planning = key;
    try {
      // Лагодження (перезапуск додатка чи інтеграції) ядро починає одразу; решта повертає план для діалогу (AH-242).
      const got = await opAsk(req);
      if (got.ops) {
        ops = got.ops;
        wasRunning = ops.current?.id ?? "";
        toast(true, t("Розпочато: {what}. Перебіг — угорі сторінки.", { what: ops.current ? `${opTitle(ops.current)} · ${ops.current.target}` : key }));
        if (key === "addon") addon = "";       // ціль не лишається «зарядженою» для випадкового повторного натискання
        if (key === "entry") entry = "";
        return;
      }
      const plan = got.plan;
      ask = {
        // назву цілі вводять лише для перезавантаження машини; оновлення й перезапуск Core — одне підтвердження
        def: { id: key, title: opTitle(plan), risk: plan.ask === "type" ? "dangerous" : "confirm", target: plan.target, running: false, summary: about(plan) },
        run: async () => {
          try {
            ops = await opStart(req, plan);
            wasRunning = ops.current?.id ?? "";
          } catch (e) {
            toast(false, why(e, t("Не вдалося почати: ядро не відповіло.")));
          }
        },
      };
    } catch (e) {
      toast(false, why(e, t("Ядро не відповіло.")));
    } finally {
      planning = "";
    }
  }
  async function loadTargets() {
    try {
      targets = await opsTargets();
    } catch {}
  }
  async function refresh(force = false, quiet = false) {
    if (!core.online) return;
    busy = force && !quiet;
    try {
      info = await loadUpdates(force);
    } catch (e) {
      if (force && !quiet) toast(false, why(e, t("Ядро не відповіло.")));
    } finally {
      busy = false;
    }
  }
  // Розбір агентом (AH-249): розмова з довідкою про оновлення. Висновок агента — думка поруч з оновленням;
  // кнопка «Оновити» та її підтвердження від нього не залежать.
  async function review(x: UpdateItem) {
    if (reviewing) return;
    if (x.review_chat) return onchat(x.review_chat); // розмова вже відкрита — ядро питати нема про що
    reviewing = x.id;
    try {
      const r = await updateReview(x.id);
      info = r;
      if (r.opened) onchat(r.opened);
    } catch (e) {
      toast(false, why(e, t("Не вдалося відкрити розмову: ядро не відповіло.")));
    } finally {
      reviewing = "";
    }
  }
  const RISK: Record<UpdateReview["risk"], [string, "ok" | "warn" | "crit"]> = { low: [N("низький"), "ok"], medium: [N("середній"), "warn"], high: [N("високий"), "crit"] };
  const NEEDED: Record<UpdateReview["needed"], string> = { yes: N("так"), optional: N("за бажанням"), no: N("ні") };
  const ADVICE: Record<UpdateReview["advice"], string> = { now: N("оновити зараз"), backup_first: N("спершу бекап"), wait: N("зачекати"), skip: N("пропустити") };
  function reviewed(r: UpdateReview): string {
    if (!Number.isFinite(r.at)) return "?";
    const d = new Date(r.at * 1000);
    return d.toLocaleString(locale(), { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
  }
  async function toggleNotes(x: UpdateItem) {
    if (x.id in notes) {
      delete notes[x.id];
      return;
    }
    try {
      notes[x.id] = (await updateNotes(x.id)) || x.summary || t("Приміток до цього випуску немає.");
    } catch (e) {
      toast(false, why(e, t("Не вдалося отримати примітки: ядро не відповіло.")));
    }
  }

  $effect(() => {
    void prefs.lang;
    refresh();
    refreshOps();
    if (!targets) loadTargets();
  });
  onMount(() => {
    let n = 0;
    const timer = setInterval(() => {
      n += 1;
      if (current || n % 20 === 0) refreshOps(); // прогін іде — стежимо щільно
      if (n % 20 === 0) refresh();
    }, 3000);
    return () => clearInterval(timer);
  });
</script>

{#snippet verdict(r: UpdateReview)}
  <div class="verdict selectable">
    <div class="marks">
      <span class="mark"><Dot state={RISK[r.risk][1]} size="s" />{t("Ризик")}: {t(RISK[r.risk][0])}</span>
      <span class="mark">{t("Потрібне дому")}: {t(NEEDED[r.needed])}</span>
      <span class="mark">{t("Порада")}: {t(ADVICE[r.advice])}</span>
    </div>
    <span>{r.why}</span>
    {#if r.benefit}<span><span class="muted">{t("Користь")}:</span> {r.benefit}</span>{/if}
    {#if r.where}<span><span class="muted">{t("Де застосувати")}:</span> {r.where}</span>{/if}
    <span class="muted by">{t("Думка агента ({by}) про версію {v}, {when}. Оновлення вона не запускає, і підтвердження від неї не змінюються.", { by: r.by || "?", v: r.version, when: reviewed(r) })}</span>
  </div>
{/snippet}

{#snippet row(x: UpdateItem)}
  <li>
    <div class="row upd">
      <Dot state={x.unavailable ? "unknown" : x.available ? "warn" : "ok"} size="s" />
      <div class="it">
        <span class="selectable">{x.name}</span>
        <span class="muted num selectable">{[versions(x), flags(x)].filter(Boolean).join(" · ")}</span>
      </div>
      {#if x.available && (x.has_notes || x.summary)}
        <Button kind="ghost" onclick={() => toggleNotes(x)}>{x.id in notes ? t("Сховати примітки") : t("Примітки до випуску")}</Button>
      {/if}
      {#if x.available && canAct && x.kind !== "firmware"}
        {#if canAgents}<Button kind="ghost" busy={reviewing === x.id} disabled={!!reviewing} onclick={() => review(x)}>
          {x.review_chat ? t("Відкрити розбір") : x.review ? t("Розібрати знову") : t("Розібрати агентом")}
        </Button>{/if}
        <Button kind="accent" busy={planning === x.id} disabled={!!current || x.in_progress} onclick={() => request(x.id, { update: x.id })}>{t("Оновити")}</Button>
      {/if}
    </div>
    {#if x.available && x.url}<span class="muted url selectable">{x.url}</span>{/if}
    {#if x.review && RISK[x.review.risk] && NEEDED[x.review.needed] && ADVICE[x.review.advice]}{@render verdict(x.review)}{/if}
    {#if x.id in notes}
      <pre class="selectable" transition:slide={{ duration: prefs.motion ? 180 : 0 }}>{notes[x.id]}</pre>
    {/if}
  </li>
{/snippet}

{#snippet changes(title: string, list: { name: string; was: string; now: string }[])}
  {#if list.length}
    <div class="grp">
      <span>{title}</span>
      {#each list.slice(0, 30) as c (c.name)}<span class="muted selectable">{c.name}: {c.was} → {c.now === "немає" ? t("немає") : c.now}</span>{/each}
      {#if list.length > 30}<span class="muted">{t("…і ще {n}", { n: list.length - 30 })}</span>{/if}
    </div>
  {/if}
{/snippet}

{#snippet report(r: OpReport)}
  <div class="report">
    <span class="muted num">
      {[r.version[0] !== r.version[1] ? `Home Assistant ${r.version[0]} → ${r.version[1]}` : `Home Assistant ${r.version[1]}`,
        r.os[0] !== r.os[1] ? `OS ${r.os[0] ?? "?"} → ${r.os[1] ?? "?"}` : "",
        t("сутностей {a} → {b}", { a: r.states[0], b: r.states[1] }),
        r.came_back ? t("повернулись до роботи: {n}", { n: r.came_back }) : "",
        r.recovered ? t("повернулись уже після звіту: {n}", { n: r.recovered }) : ""].filter(Boolean).join(" · ")}
    </span>
    {#if r.newly_unavailable.length}
      <div class="grp">
        <span>{t("Стали недоступними: {n}", { n: r.newly_unavailable.length })}</span>
        {#each r.newly_unavailable.slice(0, 30) as id (id)}<span class="muted selectable">{id}</span>{/each}
        {#if r.newly_unavailable.length > 30}<span class="muted">{t("…і ще {n}", { n: r.newly_unavailable.length - 30 })}</span>{/if}
      </div>
    {/if}
    {@render changes(t("Інтеграції, що не завантажились"), r.entries)}
    {@render changes(t("Автоматизації, що вимкнулись"), r.automations)}
    {@render changes(t("Додатки, що не запустились"), r.addons)}
    {@render changes(t("Версії додатків, що змінились"), r.addon_versions)}
  </div>
{/snippet}

{#snippet runCard(r: OpRun, open: boolean)}
  <div class="row">
    {#if r.state === "running"}<span class="live"></span>{:else}<Dot state={r.state === "done" ? "ok" : r.state === "warn" ? "warn" : r.state === "unknown" ? "unknown" : "crit"} size="s" />{/if}
    <div class="it">
      <span class="selectable">{opTitle(r)} · {r.target}{r.from && r.to ? ` · ${r.from} → ${r.to}` : ""}</span>
      <span class="muted num selectable">{[stamp(r.started), took(r), r.by, r.state === "running" ? t("виконується") : r.result].filter(Boolean).join(" · ")}</span>
      {#if r.follow_until && r.follow_until * 1000 > Date.now() && r.state === "warn"}<span class="muted resumed">{t("Mozok стежить далі до {time}: що повернеться, зникне зі звіту, а коли повернеться все — позначка зникне.", { time: new Date(r.follow_until * 1000).toLocaleTimeString(locale(), { hour: "2-digit", minute: "2-digit" }) })}</span>{/if}
      {#if r.resumed}<span class="muted resumed">{t("ядро Mozok перезапускалось під час прогону — його продовжено й доведено до звіту")}</span>{/if}
    </div>
  </div>
  {#if open}
    <ol class="steps">
      {#each r.steps as s (s.id)}
        <li class={s.state}>
          <span class="mark">{s.state === "done" ? "✓" : s.state === "failed" ? "✕" : s.state === "unknown" ? "?" : s.state === "running" ? "●" : s.state === "skipped" ? "–" : "○"}</span>
          <span>{stepTitle(s.id)}</span>
          <span class="muted selectable">{s.note}</span>
        </li>
      {/each}
    </ol>
    {#if r.report}{@render report(r.report)}{/if}
  {/if}
{/snippet}

{#if core.features?.home === false}
  <article class="card glass-2 rise head">
    <div class="row">
      <Dot state="unknown" />
      <div class="it">
        <h3>{t("Home Assistant не під'єднано")}</h3>
        <span class="muted">{t("Тут буде видно, що встановлено й що можна оновити чи перезапустити.")}</span>
      </div>
      <Button kind="accent" onclick={onsetup}>{t("Під'єднати")}</Button>
    </div>
  </article>
{:else if info === null}
  <p class="muted empty">{core.online ? t("Завантажую…") : t("Ядро не відповідає")}</p>
{:else}
  <article class="card glass-2 rise head">
    <div class="row">
      <Dot state={info.error ? "unknown" : info.available ? "warn" : "ok"} />
      <div class="it">
        <h3>{info.error || (info.available ? t("Доступно оновлень: {n}", { n: info.available }) : t("Усе актуальне"))}</h3>
        <span class="muted num">{info.at ? t("Home Assistant, стан на {t}", { t: clock(info.at) }) : ""}</span>
      </div>
      <Button {busy} onclick={() => refresh(true)}>{t("Перевірити зараз")}</Button>
    </div>
    {#if share.length}
      <div class="tiles">
        {#each share as x (x.k)}
          <div class="tile">
            <Ring value={((x.total - x.stale) / x.total) * 100} color={x.stale ? "var(--warn)" : "var(--ok)"} size={104} pulse={x.busy}>
              <b class="num in-num">{x.total - x.stale}<small>/ {x.total}</small></b>
            </Ring>
            <b>{x.title}</b>
            <span class="muted num">{x.stale ? t("чекає оновлень: {n}", { n: x.stale }) : t("усе актуальне")}</span>
          </div>
        {/each}
      </div>
    {/if}
  </article>

  {#if info.restart?.needed}
    <article class="card glass-2 rise" style:--i={1}>
      <div class="row">
        <Dot state="warn" />
        <div class="it">
          <h3>{t("Home Assistant чекає на перезапуск")}</h3>
          <span class="muted selectable">{t("Оновлене запрацює після перезапуску: {names}", { names: info.restart.for.map((x) => x.name).join(", ") })}</span>
        </div>
        {#if canAct && !info.error}<Button kind="accent" busy={planning === "core"} disabled={!!current} onclick={() => request("core", { restart: "core" })}>{t("Перезапустити")}</Button>{/if}
      </div>
    </article>
  {/if}

  {#if shown}
    <article class={["card glass-2 rise run", { banner: shown.state === "running" }]} style:--i={1}>
      <h3>{shown.state === "running" ? t("Іде контрольований прогін") : t("Останній прогін")}</h3>
      {@render runCard(shown, true)}
      {#if older.length}
        <div class="row more">
          <span class="it muted">{t("Раніше: {n}", { n: older.length })}</span>
          <Button kind="ghost" onclick={() => (history = !history)}>{history ? t("Сховати") : t("Показати")}</Button>
        </div>
        {#if history}
          <ul transition:slide={{ duration: prefs.motion ? 180 : 0 }}>
            {#each older as r (r.id)}<li>{@render runCard(r, false)}</li>{/each}
          </ul>
        {/if}
      {/if}
    </article>
  {/if}

  {#if pending.length}
    <article class="card glass-2 rise" style:--i={1}>
      <h3>{t("Доступні оновлення")}</h3>
      <ul>{#each pending as x (x.id)}{@render row(x)}{/each}</ul>
    </article>
  {/if}

  <article class="card glass-2 rise" style:--i={2}>
    <h3>{t("Система")}</h3>
    <ul>{#each system as x (x.id)}{@render row(x)}{/each}</ul>
  </article>

  <article class="card glass-2 rise" style:--i={3}>
    <h3>{t("Актуальне")}</h3>
    <ul>
      {#each [["software", t("Додатки й інтеграції"), software], ["firmware", t("Прошивки пристроїв"), firmware]] as const as [id, title, list] (id)}
        <li>
          <div class="row">
            <div class="it"><span>{title}</span><span class="muted num">{t("без оновлень: {n}", { n: list.length })}</span></div>
            {#if list.length}
              <Button kind="ghost" onclick={() => (rest = rest === id ? "" : id)}>{rest === id ? t("Сховати") : t("Показати")}</Button>
            {/if}
          </div>
          {#if rest === id}
            <ul class="sub" transition:slide={{ duration: prefs.motion ? 180 : 0 }}>{#each list as x (x.id)}{@render row(x)}{/each}</ul>
          {/if}
        </li>
      {/each}
    </ul>
  </article>

  {#if canAct}
    <article class="card glass-2 rise" style:--i={4}>
      <h3>{t("Перезапуски")}</h3>
      <ul class="restarts">
        <li>
          <div class="row">
            <div class="it"><span>Home Assistant</span><span class="muted">{t("перезапуск ядра з перевіркою конфігурації перед ним")}</span></div>
            <span class="act"><Button busy={planning === "core"} disabled={!!current} onclick={() => request("core", { restart: "core" })}>{t("Перезапустити")}</Button></span>
          </div>
        </li>
        {#if targets?.supervisor !== false}
        <li>
          <div class="row">
            <div class="it"><span>{t("Додаток Home Assistant")}</span>
              <select bind:value={addon} aria-label={t("Додаток Home Assistant")}>
                <option value="">{targets ? t("оберіть додаток") : t("Завантажую…")}</option>
                {#each targets?.addons ?? [] as a (a.slug)}<option value={a.slug}>{a.name} · {a.version}{a.state === "started" ? "" : " · " + a.state}</option>{/each}
              </select>
            </div>
            <span class="act"><Button busy={planning === "addon"} disabled={!!current || !addon} onclick={() => request("addon", { restart: "addon", target: addon })}>{t("Перезапустити")}</Button></span>
          </div>
        </li>
        {/if}
        <li>
          <div class="row">
            <div class="it"><span>{t("Інтеграція")}</span>
              <div class="pair">
                <input bind:value={filter} placeholder={t("фільтр: назва чи домен")} spellcheck="false" />
                <select bind:value={entry} aria-label={t("Інтеграція")}>
                  <option value="">{targets ? t("оберіть інтеграцію ({n})", { n: entries.length }) : t("Завантажую…")}</option>
                  {#each entries as e (e.id)}<option value={e.id}>{e.domain}: {e.title}{e.state === "loaded" ? "" : " · " + e.state}</option>{/each}
                </select>
              </div>
            </div>
            <span class="act"><Button busy={planning === "entry"} disabled={!!current || !entry} onclick={() => request("entry", { restart: "entry", target: entry })}>{t("Перезапустити")}</Button></span>
          </div>
        </li>
        {#if targets?.supervisor !== false}
        <li>
          <div class="row">
            <div class="it"><span>{t("Хост Home Assistant")}</span><span class="muted">{t("перезавантаження всієї машини з додатками")}</span></div>
            <span class="act"><Button kind="danger" busy={planning === "host"} disabled={!!current} onclick={() => request("host", { restart: "host" })}>{t("Перезапустити")}</Button></span>
          </div>
        </li>
        {/if}
        {#if targets?.pc !== false}
        <li>
          <div class="row">
            <div class="it"><span>{isWeb ? t("Комп'ютер із Mozok") : t("Цей комп'ютер")}</span><span class="muted">{t("плановий перезапуск: оновлення Windows, вікно тиші, перезавантаження")}</span></div>
            <span class="act"><Button kind="danger" busy={planning === "pc"} disabled={!!current} onclick={() => request("pc", { restart: "pc" })}>{t("Перезапустити")}</Button></span>
          </div>
        </li>
        {/if}
      </ul>
    </article>
  {/if}
  <p class="muted foot">{t("Кожна дія йде під наглядом: знімок стану, вікно тиші, сама дія, очікування й порівняння «до» й «після». Прошивки пристроїв звідси не встановлюються.")}</p>
{/if}

{#if ask}
  <Dialog action={ask.def} onconfirm={() => { const go = ask!.run; ask = null; go(); }} oncancel={() => (ask = null)} />
{/if}

<style>
  .card { border-radius: var(--r-m); padding: var(--s4) var(--s4) var(--s2); }
  .head .tiles { margin: var(--s4) 0 var(--s3); }
  .head { padding-bottom: var(--s4); }
  h3 { margin: 0 0 var(--s2); font-size: var(--f-m); font-weight: 600; }
  .head h3 { margin: 0; }
  ul { list-style: none; margin: 0; padding: 0; }
  li { padding: var(--s2) 0; }
  li + li { box-shadow: inset 0 1px 0 var(--line); }
  .sub { margin-top: var(--s2); padding-left: var(--s4); max-height: 320px; overflow-y: auto; }
  .row { display: flex; align-items: center; gap: var(--s3); min-height: 32px; }
  .it { flex: 1; display: grid; min-width: 0; gap: 1px; }
  .it .muted, .url { font-size: var(--f-xs); overflow-wrap: anywhere; }
  .url { display: block; padding-left: 20px; }
  pre {
    margin: var(--s2) 0 0; padding: var(--s3) var(--s4); max-height: 320px; overflow: auto; border-radius: var(--r-s);
    background: rgb(var(--base) / 0.55); font: 12px/1.5 "Cascadia Mono", Consolas, monospace; white-space: pre-wrap; color: var(--muted);
  }
  .verdict { display: grid; gap: 3px; margin: var(--s2) 0 0 20px; padding: var(--s2) var(--s3); border-radius: var(--r-s); background: var(--hover); font-size: var(--f-s); overflow-wrap: anywhere; }
  .marks { display: flex; flex-wrap: wrap; gap: var(--s1) var(--s4); font-weight: 600; }
  .mark { display: inline-flex; align-items: center; gap: 6px; }
  .by { font-size: var(--f-xs); }
  @media (max-width: 760px) {
    .upd { flex-wrap: wrap; justify-content: flex-end; }
    .upd > .it { flex: 1 1 calc(100% - 40px); }
    .restarts .row { flex-wrap: wrap; justify-content: flex-end; }
    .restarts .row > .it { flex: 1 1 100%; }
    .restarts li .pair { grid-template-columns: minmax(0, 1fr); }
  }
  .run { padding-bottom: var(--s4); }
  .banner { box-shadow: inset 0 0 0 1px var(--accent); }
  .live { width: 8px; height: 8px; margin: 0 1px; border-radius: 50%; background: var(--accent); color: var(--accent); animation: breathe 1.6s var(--ease) infinite; flex: none; }
  .steps { list-style: none; margin: var(--s2) 0 0; padding: 0 0 0 20px; display: grid; gap: 2px; }
  .steps li { display: grid; grid-template-columns: 18px minmax(160px, auto) 1fr; gap: var(--s2); padding: 2px 0; box-shadow: none; font-size: var(--f-s); align-items: baseline; }
  .steps .muted { font-size: var(--f-xs); overflow-wrap: anywhere; }
  .steps .pending, .steps .skipped { color: var(--faint); }
  .steps .running .mark { color: var(--accent); animation: breathe 1.6s var(--ease) infinite; }
  .steps .done .mark { color: var(--ok); }
  .steps .failed .mark { color: var(--crit); }
  .steps .unknown .mark { color: var(--warn); font-weight: 700; }
  .report { display: grid; gap: var(--s2); margin: var(--s3) 0 0 20px; padding-top: var(--s2); box-shadow: inset 0 1px 0 var(--line); font-size: var(--f-s); }
  .report .muted { font-size: var(--f-xs); overflow-wrap: anywhere; }
  .grp { display: grid; gap: 1px; max-height: 220px; overflow-y: auto; }
  .more { margin-top: var(--s2); box-shadow: inset 0 1px 0 var(--line); }
  .note { font-size: var(--f-xs); }
  .resumed { font-style: italic; }
  /* Перезапуски: кнопки однієї ширини в одній колонці; поля вибору — на всю ширину рядка до кнопки */
  .restarts .row { align-items: center; gap: var(--s4); }
  .restarts .it { gap: 6px; }
  .restarts select { width: 100%; }
  .restarts .pair { display: grid; grid-template-columns: minmax(140px, 260px) minmax(0, 1fr); gap: var(--s2); }
  .act { flex: none; width: 148px; display: flex; justify-content: flex-end; text-align: right; }
  .act :global(.btn) { width: 100%; }
  .restarts li:has(select) .act { align-self: flex-end; }
  .pair { display: flex; gap: var(--s2); flex-wrap: wrap; }
  .pair input { flex: 1 1 140px; }
  .pair select { flex: 2 1 220px; }
  select, input {
    min-width: 0; min-height: 30px; margin-top: 3px; padding: var(--s1) var(--s3); border: 0; border-radius: var(--r-s);
    background: var(--hover); color: var(--text); box-shadow: inset 0 0 0 1px var(--line); font: inherit; font-size: var(--f-s);
  }
  input { user-select: text; -webkit-user-select: text; }
  select:focus, input:focus { outline: none; box-shadow: inset 0 0 0 2px var(--accent); }
  input::placeholder { color: var(--faint); }
  option { background: rgb(var(--base)); color: var(--text); }
  .empty { padding: var(--s5); }
  .foot { font-size: var(--f-xs); padding: 0 var(--s2); }
</style>
