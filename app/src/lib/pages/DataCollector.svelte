<script lang="ts">
  // Вкладка «Колектор» сторінки «Дані»: стан і потік подій, що й скільки збирається, пауза й перезапуск.
  import { onMount } from "svelte";
  import { core, isWeb, runAction, why } from "$lib/core.svelte";
  import { dataCollector, dataCollectorPause, dataSettings, dataSettingsApply, dataSettingsTry } from "$lib/data";
  import { ROLES, hh, num, roleName, size, stamp } from "$lib/dataNames";
  import { t } from "$lib/i18n.svelte";
  import { prefs } from "$lib/prefs.svelte";
  import type { ActionDef, CollectorInfo, CollectorPatch, CollectorPlan, CollectorSettings, CollectorTunables } from "$lib/types";
  import Button from "$lib/ui/Button.svelte";
  import Dialog from "$lib/ui/Dialog.svelte";
  import Dot from "$lib/ui/Dot.svelte";
  import Bars from "$lib/ui/charts/Bars.svelte";
  import Stack from "$lib/ui/charts/Stack.svelte";

  let { active, busy = $bindable(), toast }: { active: boolean; busy: string; toast: (ok: boolean, text: string) => void } = $props();
  let ask = $state<{ def: ActionDef; run: () => void } | null>(null);
  let col = $state<CollectorInfo | null>(null);
  let sets = $state<CollectorSettings | null>(null);
  let draft = $state<CollectorTunables | null>(null);
  let newDomain = $state("");
  const canAct = $derived(!isWeb || core.web.can_act);
  const tel = $derived(col?.telemetry ?? {});
  const hourMax = $derived(Math.max(1, ...(col?.hourly ?? []).map((x) => x.n)));
  const skips = $derived((tel.skips && typeof tel.skips === "object" ? tel.skips : {}) as Record<string, number>);
  const flow = $derived.by(() => {
    const got = Number(tel.events_in ?? 0), wr = Number(tel.written ?? 0), sk = Number(tel.skip_scope ?? 0);
    const band = Number(tel.skip_band ?? 0), dup = Number(tel.skip_dup ?? 0);
    // Записане рахується разом із подіями камер і дозаповненим з історії, яких у «отримано» немає, — тому решта не від'ємна.
    return [
      { key: "w", label: t("записано"), value: wr, color: "var(--viz-1)" },
      { key: "b", label: t("відсіяно: зміна менша за поріг"), value: band, color: "var(--viz-2)" },
      { key: "d", label: t("відсіяно: повтор того самого стану"), value: dup, color: "var(--viz-3)" },
      { key: "s", label: t("відсіяно: поза скоупом збору"), value: sk, color: "var(--unknown)" },
      { key: "o", label: t("інше: без значення або ще в буфері"), value: Math.max(0, got - wr - sk - band - dup), color: "var(--line-strong, var(--line))" },
    ].filter((x) => x.value > 0 || x.key === "w");
  });
  const SKIPS: Record<string, () => string> = {
    adaptive_lighting: () => t("службові перемикачі Adaptive Lighting"), registry: () => t("реєстр Home Assistant ще не завантажився"),
    phone: () => t("телефони мешканців"), excluded: () => t("власні сутності Mozok і виключені вручну"), domain: () => t("тип сутності не збирається"),
    noise: () => t("лічильники об'єктів і службові значення"), internal: () => t("внутрішні датчики пристроїв"),
    numeric: () => t("числові датчики, які пишуться деінде"), no_value: () => t("стан недоступний або не число"), other: () => t("інше"),
  };
  const skipRows = $derived(Object.entries(skips).sort((a, b) => b[1] - a[1]));
  const skipMax = $derived(Math.max(1, ...skipRows.map((x) => x[1])));
  const BANDS: Record<string, () => string> = {
    temperature: () => t("Температура, °"), humidity: () => t("Вологість, %"), atmospheric_pressure: () => t("Тиск"), battery: () => t("Батарея, %"),
  };
  const patch = $derived.by(() => {
    const out: Partial<CollectorTunables> = {};
    if (!sets || !draft) return out;
    const cur = sets.current, same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b);
    if (!same([...draft.roles].sort(), cur.roles)) out.roles = [...draft.roles].sort();
    if (!same([...draft.extra_domains].sort(), cur.extra_domains)) out.extra_domains = [...draft.extra_domains].sort();
    if (draft.retention_days !== cur.retention_days) out.retention_days = draft.retention_days;
    if (!same(draft.bands, cur.bands)) out.bands = draft.bands;
    return out;
  });
  const dirty = $derived(Object.keys(patch).length > 0);
  const domains = $derived(sets && draft ? [...new Set([...sets.domains_known, ...draft.extra_domains])].sort() : []);
  async function loadCollector() {
    try {
      col = await dataCollector();
    } catch {}
    if (!sets || !dirty) loadSettings();
  }
  function copy(x: CollectorTunables): CollectorTunables {
    return { roles: [...x.roles], extra_domains: [...x.extra_domains], retention_days: x.retention_days, bands: { ...x.bands } };
  }
  async function loadSettings() {
    try {
      const x = await dataSettings();
      if (!sets || !dirty) draft = copy(x.current);
      sets = x;
    } catch {}
  }
  function flip(list: string[], v: string): string[] {
    return list.includes(v) ? list.filter((x) => x !== v) : [...list, v];
  }
  function addDomain() {
    const v = newDomain.trim().toLowerCase();
    if (!draft || !/^[a-z0-9_]{1,40}$/.test(v)) return toast(false, t("Тип сутності — як у Home Assistant: малі латинські літери, цифри й підкреслення."));
    if (!draft.extra_domains.includes(v)) draft.extra_domains = [...draft.extra_domains, v];
    newDomain = "";
  }
  function applied(r: { settings: CollectorSettings; collector: CollectorInfo }) {
    sets = r.settings;
    col = r.collector;
    draft = copy(r.settings.current);
    toast(true, t("Налаштування збору збережено; діють одразу."));
  }
  function planDialog(p: CollectorPatch, plan: CollectorPlan) {
    const danger = plan.risk === "dangerous";
    const purge = plan.purge;
    ask = {
      def: {
        id: "data.collector_settings", risk: plan.risk === "safe" ? "confirm" : plan.risk, running: false,
        title: danger ? t("Скоротити термін зберігання") : t("Зберегти налаштування збору"),
        target: danger ? String(plan.retention.now) : plan.dropped.map((x) => ROLES[x]?.() ?? x).join(", "),
        summary: [
          plan.dropped.length ? t("Події цих ролей і типів перестануть записуватись. Уже зібране лишається в базі.") : "",
          danger ? t("Термін зберігання зміниться з {a} до {b} днів.", { a: plan.retention.was ?? "—", b: plan.retention.now ?? "—" }) : "",
          danger && purge ? (purge.files
            ? t("Під час найближчого щогодинного обслуговування колектор сам видалить файли, старші за новий термін: {n} з {m}, {s}. Повернути їх можна буде лише з бекапу.", { n: purge.files, m: purge.of_files, s: size(purge.bytes) })
            : t("Зараз файлів, старших за новий термін, немає; надалі старша історія видалятиметься сама.")) : "",
          danger ? t("Щоб підтвердити, введіть новий термін цифрами.") : "",
        ].filter(Boolean).join(" "),
      },
      run: async () => {
        busy = "settings";
        try {
          applied(await dataSettingsApply(p, plan));
        } catch (e) {
          toast(false, why(e, t("Ядро не відповіло.")));
        } finally {
          busy = "";
        }
      },
    };
  }
  async function saveSettings(p: CollectorPatch = patch) {
    busy = "settings";
    try {
      const r = await dataSettingsTry(p);
      if ("applied" in r) applied(r.applied);
      else planDialog(p, r.plan);
    } catch (e) {
      toast(false, why(e, t("Ядро не відповіло.")));
    } finally {
      busy = "";
    }
  }
  async function setPause(on: boolean) {
    busy = "pause";
    try {
      col = await dataCollectorPause(on);
      toast(true, on ? t("Колектор на паузі.") : t("Колектор знову збирає події."));
    } catch (e) {
      toast(false, why(e, t("Ядро не відповіло.")));
    } finally {
      busy = "";
    }
  }
  function pause() {
    ask = {
      def: { id: "data.collector_pause", title: t("Поставити колектор на паузу"), risk: "confirm", target: t("Колектор подій"), running: false,
        summary: t("Колектор перестане записувати події дому. Після зняття паузи пропущене дозаповниться з історії Home Assistant, якщо пауза тривала до 12 годин; довша пауза лишиться в даних розривом. Наявні дані пауза не чіпає.") },
      run: () => setPause(true),
    };
  }
  function restartCollector() {
    ask = {
      def: { id: "collector.restart", title: t("Перезапустити колектор"), risk: "confirm", target: t("Колектор подій"), running: false,
        summary: t("Процес колектора запише буфер, завершиться й стартує знову. Пропущене за цей час він дочитає з історії Home Assistant.") },
      run: async () => {
        busy = "restart";
        const r = await runAction("collector.restart", true);
        busy = "";
        toast(r.ok, r.result);
        loadCollector();
      },
    };
  }

  $effect(() => {
    void prefs.lang;
    if (core.online && active) loadCollector();
  });
  onMount(() => {
    const iv = setInterval(() => {
      if (core.online && active) loadCollector();
    }, 15000);
    return () => clearInterval(iv);
  });
</script>

{#if active}
  {#if col === null}
    <p class="muted empty">{core.online ? t("Завантажую…") : t("Ядро не відповідає")}</p>
  {:else if !col.enabled}
    <article class="card glass-2 rise"><h3>{t("Колектор вимкнено")}</h3>
      <p class="muted">{t("Він записує зміни станів у домі, щоб бачити звички: коли встають, де буває світло без людей.")}
        {col.installed === false ? t("Збирає події окрема програма behavior/collector.py у теці дому; у цьому домі її немає, а до складу Mozok вона поки не входить.") : t("Увімкнути: у config.yaml ядра engines → collector → enabled: true, далі перезапустити ядро.")}</p></article>
  {:else}
    <article class="card glass-2 rise head">
      <div class="row">
        <Dot state={col.paused ? "warn" : col.health === "ok" && tel.live !== false ? "ok" : col.health === "ok" ? "unknown" : "warn"} />
        <div class="it">
          <h3>{col.paused ? t("Колектор на паузі") : col.health === "ok" ? t("Колектор збирає події") : col.health === "reconnecting" ? t("Колектор під'єднується до Home Assistant") : col.health === "standby" ? t("Колектор чекає: стор зайнятий іншим процесом") : t("Колектор не працює")}</h3>
          <span class="muted selectable">{col.paused ? t("з {t}, поставив {by}", { t: stamp(col.paused.at), by: col.paused.by }) : col.last_error || (tel.disk_paused ? t("мало місця на диску: запис зупинено, відкинуто подій {n}", { n: num(tel.dropped) }) : tel.started ? t("окремий процес, працює з {t}", { t: stamp(Number(tel.started)) }) : t("підписка на зміни стану в Home Assistant"))}</span>
        </div>
        {#if canAct}
          {#if col.paused}<Button kind="accent" busy={busy === "pause"} onclick={() => setPause(false)}>{t("Зняти паузу")}</Button>
          {:else}<Button busy={busy === "pause"} onclick={pause}>{t("Пауза")}</Button>{/if}
          {#if tel.pid}<Button kind="ghost" busy={busy === "restart"} onclick={restartCollector}>{t("Перезапустити")}</Button>{/if}
        {/if}
      </div>
    </article>

    <article class="card glass-2 rise" style:--i={1}>
      <h3>{t("Потік від запуску колектора")}</h3>
      <div class="stats">
        <div><b class="num">{tel.in_per_sec ?? "—"}</b><span class="muted">{t("подій за секунду")}</span></div>
        <div><b class="num">{num(tel.events_in)}</b><span class="muted">{t("отримано")}</span></div>
        <div><b class="num">{num(tel.written)}</b><span class="muted">{t("записано")}</span></div>
        <div><b class="num">{num(tel.skip_scope)}</b><span class="muted">{t("відсіяно: поза скоупом збору")}</span></div>
        <div><b class="num">{num(tel.gaps)}</b><span class="muted">{t("розривів")}</span></div>
        <div><b class="num">{num(tel.backfilled)}</b><span class="muted">{t("дозаповнено з історії")}</span></div>
        <div><b class="num">{num(tel.frigate)}</b><span class="muted">{t("подій із камер")}</span></div>
        <div><b class="num">{num(tel.people)}</b><span class="muted">{t("подій про людей")}</span></div>
      </div>
      {#if Number(tel.events_in ?? 0) > 0}<div class="flow"><Stack parts={flow} format={num} label={t("Що стається з отриманими подіями")} /></div>{/if}
    </article>

    {#if skipRows.length}
      <article class="card glass-2 rise" style:--i={1}>
        <h3>{t("Чому події не записано")}</h3>
        <ul class="list">
          {#each skipRows as [k, n] (k)}
            <li class="cut">
              <span>{SKIPS[k]?.() ?? k}</span>
              <span class="track"><i style:width={`${(n / skipMax) * 100}%`}></i></span>
              <span class="num muted">{num(n)}</span>
            </li>
          {/each}
        </ul>
        <p class="muted foot">{t("Лічильники від запуску колектора. Відсіяне за порогом і повтори — на діаграмі вище.")}</p>
      </article>
    {/if}

    <article class="card glass-2 rise" style:--i={2}>
      <h3>{t("Записано за годину, остання доба")}</h3>
      <Bars bars={col.hourly.map((x) => ({ key: x.t, value: x.n, tip: `${hh(x.t)} · ${num(x.n)}` }))} label={t("Записано за годину, остання доба")}
            left={col.hourly.length ? hh(col.hourly[0].t) : ""} right={col.hourly.length ? hh(col.hourly[col.hourly.length - 1].t) : ""}
            caption={t("найбільше за годину: {n}", { n: num(hourMax) })} height={120} />
    </article>

    <article class="card glass-2 rise" style:--i={3}>
      <h3>{t("Що й скільки збирається")}</h3>
      {#if sets && draft}
        <div class="set">
          <div class="lbl"><span>{t("Ролі з моделі будинку")}</span><span class="muted">{t("події сутностей із цими ролями записуються")}</span></div>
          <div class="chips">
            {#each sets.roles_known as r (r)}
              <button class={["chip", { on: draft.roles.includes(r) }]} aria-pressed={draft.roles.includes(r)} disabled={!canAct} onclick={() => (draft!.roles = flip(draft!.roles, r))}>{roleName(r)}</button>
            {/each}
          </div>
          <div class="lbl"><span>{t("Додаткові типи сутностей")}</span><span class="muted">{t("кожна зміна стану сутностей цих типів, навіть поза моделлю")}</span></div>
          <div class="chips">
            {#each domains as x (x)}
              <button class={["chip", "mono", { on: draft.extra_domains.includes(x) }]} aria-pressed={draft.extra_domains.includes(x)} disabled={!canAct} onclick={() => (draft!.extra_domains = flip(draft!.extra_domains, x))}>{x}</button>
            {/each}
            {#if canAct}
              <input class="add" bind:value={newDomain} placeholder={t("додати тип")} spellcheck="false" onkeydown={(e) => e.key === "Enter" && addDomain()} />
            {/if}
          </div>
          <div class="lbl"><span>{t("Пороги запису")}</span><span class="muted">{t("зміна, менша за поріг, не записується")}</span></div>
          <div class="nums">
            {#each Object.keys(draft.bands) as k (k)}
              <label><span class="muted">{BANDS[k]?.() ?? k}</span>
                <input type="number" step="0.1" min={sets.limits.bands[k]?.[0]} max={sets.limits.bands[k]?.[1]} disabled={!canAct} bind:value={draft.bands[k]} /></label>
            {/each}
          </div>
          <div class="lbl"><span>{t("Термін зберігання")}</span><span class="muted">{t("старші файли колектор прибирає сам; скорочення потребує підтвердження")}</span></div>
          <div class="nums">
            <label><span class="muted">{t("днів")}</span>
              <input type="number" step="1" min={sets.limits.retention_days[0]} max={sets.limits.retention_days[1]} disabled={!canAct} bind:value={draft.retention_days} /></label>
          </div>
        </div>
        <ul class="facts">
          <li><div class="it"><span>{t("Енергетичних датчиків")}</span><span class="muted num">{col.settings.energy}</span></div></li>
          <li><div class="it"><span>{t("Дозаповнення після розриву")}</span><span class="muted num">{col.settings.backfill_max_sec != null ? t("до {n} год", { n: Math.round(col.settings.backfill_max_sec / 3600) }) : "—"}</span></div></li>
        </ul>
        {#if canAct}
          <div class="row end">
            <span class="muted foot grow">{dirty ? t("Є незбережені зміни.") : sets.changed.length ? t("Змінено відносно типових: {n}.", { n: sets.changed.length }) : t("Типові налаштування колектора.")}</span>
            {#if sets.changed.length && !dirty}<Button kind="ghost" busy={busy === "settings"} onclick={() => saveSettings({ reset: true })}>{t("Повернути типові")}</Button>{/if}
            {#if dirty}<Button kind="ghost" onclick={() => (draft = copy(sets!.current))}>{t("Скасувати зміни")}</Button>{/if}
            <Button kind="accent" busy={busy === "settings"} disabled={!dirty} onclick={() => saveSettings()}>{t("Зберегти")}</Button>
          </div>
        {/if}
      {:else}
        <ul>
          <li><div class="it"><span>{t("Ролі з моделі будинку")}</span><span class="muted">{col.settings.roles.map(roleName).join(", ") || "—"}</span></div></li>
          <li><div class="it"><span>{t("Додаткові типи сутностей")}</span><span class="muted selectable">{col.settings.extra_domains.join(", ") || "—"}</span></div></li>
          <li><div class="it"><span>{t("Термін зберігання")}</span><span class="muted num">{col.settings.retention_days != null ? t("{n} днів", { n: col.settings.retention_days }) : "—"}</span></div></li>
        </ul>
      {/if}
    </article>
  {/if}
{/if}

{#if ask}
  <Dialog action={ask.def} onconfirm={() => { const go = ask!.run; ask = null; go(); }} oncancel={() => (ask = null)} />
{/if}

<style>
  .card { border-radius: var(--r-m); padding: var(--s4); }
  h3 { margin: 0 0 var(--s2); font-size: var(--f-m); font-weight: 600; }
  .head h3, .row h3 { margin: 0; }
  ul { list-style: none; margin: 0; padding: 0; }
  li { padding: var(--s2) 0; }
  li + li { box-shadow: inset 0 1px 0 var(--line); }
  .row { display: flex; align-items: center; gap: var(--s3); min-height: 32px; flex-wrap: wrap; }
  .it { flex: 1; display: grid; min-width: 200px; gap: 1px; }
  .it .muted, .foot { font-size: var(--f-xs); overflow-wrap: anywhere; }
  .list { max-height: 460px; overflow-y: auto; margin-top: var(--s2); }
  .foot { margin: var(--s2) 0 0; }
  .empty { padding: var(--s5); }
  .chips { display: flex; flex-wrap: wrap; gap: var(--s2); }
  .chip {
    display: inline-flex; align-items: center; gap: var(--s2); min-height: 28px; padding: 2px var(--s3); border: 0; border-radius: 999px;
    background: var(--hover); color: var(--text); box-shadow: inset 0 0 0 1px var(--line); font: inherit; font-size: var(--f-s);
  }
  .chip.on { background: var(--accent); color: #fff; box-shadow: none; }
  input {
    min-width: 0; min-height: 30px; padding: var(--s1) var(--s3); border: 0; border-radius: var(--r-s);
    background: var(--hover); color: var(--text); box-shadow: inset 0 0 0 1px var(--line); font: inherit; font-size: var(--f-s);
  }
  input { user-select: text; -webkit-user-select: text; }
  input:focus { outline: none; box-shadow: inset 0 0 0 2px var(--accent); }
  input::placeholder { color: var(--faint); }
  .stats { display: grid; grid-template-columns: repeat(auto-fill, minmax(170px, 1fr)); gap: var(--s3) var(--s4); }
  .stats div { display: grid; gap: 1px; }
  .stats b { font-size: 18px; font-weight: 600; }
  .stats .muted { font-size: var(--f-xs); }
  .flow { margin-top: var(--s4); }
  .cut { display: grid; grid-template-columns: minmax(120px, 1.2fr) 2fr auto; gap: var(--s3); align-items: center; font-size: var(--f-s); }
  .cut > :first-child { overflow-wrap: anywhere; }
  .track { height: 8px; border-radius: 999px; background: var(--hover); overflow: hidden; }
  .track i { display: block; height: 100%; border-radius: 999px; background: var(--accent); }
  .set { display: grid; gap: var(--s2); }
  .lbl { display: grid; gap: 1px; margin-top: var(--s3); }
  .lbl:first-child { margin-top: 0; }
  .lbl .muted, .nums .muted { font-size: var(--f-xs); }
  .chip:disabled { opacity: 0.6; }
  .chip.mono { font-size: var(--f-xs); }
  .add { width: 130px; min-height: 28px; border-radius: 999px; font-size: var(--f-xs); }
  .nums { display: grid; grid-template-columns: repeat(auto-fill, minmax(140px, 1fr)); gap: var(--s3); }
  .nums label { display: grid; gap: var(--s1); }
  .nums input { width: 100%; }
  .facts { margin-top: var(--s3); box-shadow: inset 0 1px 0 var(--line); }
  .row.end { justify-content: flex-end; margin-top: var(--s3); }
  .grow { flex: 1; min-width: 200px; margin: 0; }
</style>
