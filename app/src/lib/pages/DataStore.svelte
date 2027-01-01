<script lang="ts">
  // Вкладка «База» сторінки «Дані»: розмір і цілість файлів, зрізи, експорт, патерни.
  import { onMount } from "svelte";
  import { core, isWeb, remote, why } from "$lib/core.svelte";
  import { dataExport, dataHeat, dataPatterns, dataSlice, dataStore, dataVerify } from "$lib/data";
  import { num, roleName, size, stamp } from "$lib/dataNames";
  import { locale, t } from "$lib/i18n.svelte";
  import { prefs } from "$lib/prefs.svelte";
  import type { HeatInfo, ModelInfo, PatternsInfo, SliceInfo, StoreExport, StoreInfo } from "$lib/types";
  import Button from "$lib/ui/Button.svelte";
  import Dot from "$lib/ui/Dot.svelte";
  import Bars from "$lib/ui/charts/Bars.svelte";
  import Heat from "$lib/ui/charts/Heat.svelte";
  import Seg from "$lib/ui/Seg.svelte";

  // Модель потрібна лише для назв зон і ролей; тримає й завантажує її сторінка.
  let { active, model, busy = $bindable(), loadModel, toast }: {
    active: boolean; model: ModelInfo | null; busy: string; loadModel: () => void; toast: (ok: boolean, text: string) => void;
  } = $props();
  let store = $state<StoreInfo | null>(null);
  let dim = $state<"role" | "zone" | "entity" | "hour" | "domain">("role");
  let hours = $state<"24" | "168" | "720">("24");
  let cut = $state<SliceInfo | null>(null);
  let cutBusy = $state(false);
  let pats = $state<PatternsInfo | null>(null);
  let withAuto = $state(false);
  let heat = $state<HeatInfo | null>(null);
  let cutZone = $state("");
  let cutRole = $state("");
  let grow = $state<"30" | "90">("30");
  let exported = $state<StoreExport | null>(null);
  const canAct = $derived(!isWeb || core.web.can_act);
  const areas = $derived((model?.floors ?? []).flatMap((f) => f.areas));
  const growDays = $derived((store?.days ?? []).slice(0, -1).slice(-Number(grow)));
  const dayName = (ts: number) => new Date(ts * 1000).toLocaleDateString(locale(), { weekday: "short", day: "numeric" });
  const cutMax = $derived(Math.max(1, ...(cut?.top ?? []).map((x) => x.count)));
  const zoneName = (z: string | null | undefined) => (z ? (areas.find((a) => a.id === z)?.name ?? z) : t("без зони"));
  function keyName(k: string | null): string {
    if (dim === "role") return roleName(k);
    if (dim === "zone") return zoneName(k);
    if (dim === "hour" && k) {
      // година в сторі — UTC; показуємо місцеву
      const d = new Date();
      d.setUTCHours(Number(k), 0, 0, 0);
      return d.toLocaleTimeString(locale(), { hour: "2-digit", minute: "2-digit" });
    }
    return k ?? "—";
  }
  function lag(s: number): string {
    return s < 90 ? t("{n} с", { n: Math.round(s) }) : t("{n} хв", { n: Math.round(s / 60) });
  }
  async function loadStore() {
    try {
      store = await dataStore();
      heat = await dataHeat(7);
    } catch {}
    if (!model) loadModel(); // назви зон і ролей для фільтрів зрізу
  }
  async function verify() {
    busy = "verify";
    try {
      const v = await dataVerify();
      if (store) store.verified = v;
      toast(v.ok, v.ok ? t("Файли бази цілі: {n}.", { n: v.files }) : t("Пошкоджених файлів: {n}.", { n: v.bad.length }));
    } catch (e) {
      toast(false, why(e, t("Ядро не відповіло.")));
    } finally {
      busy = "";
    }
  }
  async function doExport(format: "csv" | "parquet") {
    busy = "export-" + format;
    try {
      exported = await dataExport(Number(hours), cutZone, cutRole, format);
      toast(true, t("Збережено записів: {n}.", { n: num(exported.records) }));
    } catch (e) {
      toast(false, why(e, t("Ядро не відповіло.")));
    } finally {
      busy = "";
    }
  }
  async function loadCut() {
    cutBusy = true;
    try {
      cut = await dataSlice(dim, Number(hours), cutZone, cutRole);
    } catch (e) {
      toast(false, why(e, t("Ядро не відповіло.")));
    } finally {
      cutBusy = false;
    }
  }
  async function loadPatterns(refresh = false) {
    busy = "patterns";
    try {
      pats = await dataPatterns(168, withAuto, refresh);
    } catch (e) {
      toast(false, why(e, t("Ядро не відповіло.")));
    } finally {
      busy = "";
    }
  }

  $effect(() => {
    void dim; void hours; void cutZone; void cutRole;
    if (active) loadCut();
  });
  $effect(() => {
    void prefs.lang;
    if (core.online && active) loadStore();
  });
  onMount(() => {
    const iv = setInterval(() => {
      if (core.online && active) loadStore();
    }, 15000);
    return () => clearInterval(iv);
  });
</script>

{#if active}
  {#if store === null}
    <p class="muted empty">{core.online ? t("Завантажую…") : t("Ядро не відповідає")}</p>
  {:else}
    <article class="card glass-2 rise head">
      <div class="row">
        <Dot state={store.files ? (store.free_bytes != null && store.free_floor_bytes != null && store.free_bytes < store.free_floor_bytes ? "warn" : "ok") : "unknown"} />
        <div class="it">
          <h3>{store.files ? t("База: {s}, днів: {n}", { s: size(store.bytes), n: store.days_count }) : t("База порожня")}</h3>
          {#if !store.files}<span class="muted">{t("Сюди колектор складає зміни станів, по файлу на день. Перші дані з'являться за кілька хвилин після його запуску.")}</span>{/if}
          <span class="muted selectable">{store.dir}</span>
        </div>
      </div>
    </article>

    <article class="card glass-2 rise" style:--i={1}>
      <h3>{t("Розмір і місце")}</h3>
      <div class="stats">
        <div><b class="num">{store.oldest ?? "—"}</b><span class="muted">{t("найстаріший запис")}</span></div>
        <div><b class="num">{size(store.avg_day_bytes)}</b><span class="muted">{t("на день, середнє за тиждень")}</span></div>
        <div><b class="num">{size(store.year_bytes)}</b><span class="muted">{t("прогноз на рік")}</span></div>
        <div><b class="num">{size(store.today_bytes)}</b><span class="muted">{t("сьогодні, ще не стиснено")}</span></div>
        <div><b class="num">{size(store.free_bytes)}</b><span class="muted">{t("вільно на диску")}</span></div>
        <div><b class="num">{size(store.cap_bytes)}</b><span class="muted">{t("стеля розміру бази")}</span></div>
        <div><b class="num">{store.retention_days != null ? t("{n} днів", { n: store.retention_days }) : "—"}</b><span class="muted">{t("термін зберігання")}</span></div>
        <div><b class="num">{size(store.free_floor_bytes)}</b><span class="muted">{t("поріг вільного місця: нижче — запис на паузі")}</span></div>
      </div>
      <div class="flow">
        <div class="row end"><Seg bind:value={grow} label={t("Період")} options={[["30", t("30 днів")], ["90", t("90 днів")]]} /></div>
        <Bars bars={growDays.map((x) => ({ key: x.day, value: x.bytes, tip: `${x.day} · ${size(x.bytes)}` }))} label={t("Розмір за день")}
              left={growDays[0]?.day ?? ""} right={growDays[growDays.length - 1]?.day ?? ""}
              caption={t("розмір за день, стиснено; разом за період {s}", { s: size(growDays.reduce((a, x) => a + x.bytes, 0)) })} />
      </div>
      <p class="muted foot">{t("Коли місця на диску мало, колектор лише зупиняє запис; історію він сам не стирає.")}</p>
    </article>

    <article class="card glass-2 rise" style:--i={2}>
      <div class="row">
        <Dot state={!store.verified ? "unknown" : store.verified.ok && !store.verified.missing_days.length ? "ok" : store.verified.ok ? "warn" : "crit"} />
        <div class="it"><h3>{t("Цілість файлів")}</h3>
          <span class="muted num">{store.verified
            ? t("перевірено {t}: файлів {f}, записів {r}", { t: stamp(store.verified.at), f: num(store.verified.files), r: num(store.verified.records) })
            : t("ще не перевіряли; кожен файл читається до кінця, нічого не змінюється")}</span></div>
        {#if canAct}<Button busy={busy === "verify"} disabled={!!busy || store.verifying} onclick={verify}>{t("Перевірити")}</Button>{/if}
      </div>
      {#if store.verified && (store.verified.bad.length || store.verified.missing_days.length)}
        <ul class="list">
          {#each store.verified.bad as x (x.file)}
            <li class="ent"><span class="selectable">{x.file}</span>
              <span class="muted selectable">{x.error === "empty" ? t("файл порожній") : x.error === "json" ? t("останній запис обірвано") : t("файл не читається до кінця")}{x.detail ? " · " + x.detail : ""}</span></li>
          {/each}
          {#if store.verified.missing_days.length}
            <li class="ent"><span>{t("Дні без файла: {n}", { n: store.verified.missing_days.length })}</span>
              <span class="muted selectable">{store.verified.missing_days.slice(0, 40).join(", ")}{store.verified.missing_days.length > 40 ? " …" : ""}</span></li>
          {/if}
        </ul>
      {/if}
    </article>

    {#if heat}
      <article class="card glass-2 rise pad" style:--i={2}>
        <h3>{t("Коли дім найактивніший")}</h3>
        <Heat rows={heat.days.map(dayName)} cols={Array.from({ length: 24 }, (_, h) => String(h).padStart(2, "0"))} values={heat.values} label={t("Записів за годину, останній тиждень")}
              caption={t("записів за годину, останній тиждень; насиченіше — більше")}
              tip={(r, c, v) => `${dayName(heat!.days[r])}, ${String(c).padStart(2, "0")}:00 · ${v == null ? t("ще не настала") : num(v)}`} />
      </article>
    {/if}

    <article class="card glass-2 rise" style:--i={2}>
      <h3>{t("Зрізи")}</h3>
      <div class="filters">
        <Seg bind:value={dim} label={t("Зріз")} options={[["role", t("Роль")], ["zone", t("Зона")], ["entity", t("Сутність")], ["hour", t("Година")], ["domain", t("Тип")]]} />
        <Seg bind:value={hours} label={t("Період")} options={[["24", t("доба")], ["168", t("тиждень")], ["720", t("місяць")]]} />
        <select bind:value={cutZone} aria-label={t("Зона")}>
          <option value="">{t("усі зони")}</option>
          {#each areas as a (a.id)}<option value={a.id}>{a.name}</option>{/each}
        </select>
        <select bind:value={cutRole} aria-label={t("Роль")}>
          <option value="">{t("усі ролі")}</option>
          {#each Object.keys(model?.totals.roles ?? {}) as r (r)}<option value={r}>{roleName(r)}</option>{/each}
        </select>
      </div>
      {#if cut}
        <ul class={["list", { dim: cutBusy }]}>
          {#each cut.top as x (x.key)}
            <li class="cut">
              <span class="selectable">{keyName(x.key)}</span>
              <span class="track"><i style:width={`${(x.count / cutMax) * 100}%`}></i></span>
              <span class="num muted">{num(x.count)}</span>
            </li>
          {/each}
        </ul>
        <p class="muted foot">{t("Усього записів за період: {n}", { n: num(cut.total) })}</p>
        {#if !remote()}
          <div class="row end">
            <span class="muted foot grow selectable">{exported ? t("Збережено: {f} · {s}", { f: exported.file, s: size(exported.bytes) }) : t("Записи за цей період і фільтр можна зберегти файлом у {d}. База не змінюється.", { d: store.export_dir ?? "" })}</span>
            <Button busy={busy === "export-csv"} disabled={!!busy || !cut.total} onclick={() => doExport("csv")}>{t("Експорт у CSV")}</Button>
            <Button busy={busy === "export-parquet"} disabled={!!busy || !cut.total} onclick={() => doExport("parquet")}>{t("Експорт у Parquet")}</Button>
          </div>
        {/if}
      {:else}
        <p class="muted">{t("Завантажую…")}</p>
      {/if}
    </article>

    <article class="card glass-2 rise" style:--i={3}>
      <div class="row">
        <div class="it"><h3>{t("Патерни: що зазвичай іде одне за одним")}</h3>
          <span class="muted">{pats ? t("за тиждень, пораховано {t}", { t: stamp(pats.at) }) : t("за тиждень; рахунок триває кілька секунд")}</span></div>
        <Seg bind:value={withAuto} label={t("Автоматизації")} options={[[false, t("без автоматизованого")], [true, t("усе")]]} onchange={(v) => { withAuto = v; if (pats) loadPatterns(); }} />
        <Button busy={busy === "patterns"} onclick={() => loadPatterns(!!pats)}>{pats ? t("Перерахувати") : t("Порахувати")}</Button>
      </div>
      {#if pats}
        <ul class="list">
          {#each pats.candidates as p (p.a.eid + p.a.state + p.b.eid + p.b.state)}
            <li class="ent">
              <span class="selectable">{p.a.name || p.a.eid} <span class="muted">{p.a.state}</span> → {p.b.name || p.b.eid} <span class="muted">{p.b.state}</span></span>
              <span class="muted num">{[zoneName(p.a.zone) === zoneName(p.b.zone) ? zoneName(p.a.zone) : `${zoneName(p.a.zone)} → ${zoneName(p.b.zone)}`,
                t("разів: {n}", { n: p.support }), t("у {n} % випадків", { n: Math.round(p.p_b_given_a * 100) }), t("через {t}", { t: lag(p.median_lag_s) }),
                p.already_automated ? t("уже автоматизовано") : ""].filter(Boolean).join(" · ")}</span>
            </li>
          {/each}
        </ul>
        {#if !pats.candidates.length}<p class="muted">{t("Стійких послідовностей за цей період не знайдено.")}</p>{/if}
      {/if}
    </article>
  {/if}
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
  .it .muted, .ent .muted, .foot { font-size: var(--f-xs); overflow-wrap: anywhere; }
  .ent { display: grid; gap: 1px; }
  .list { max-height: 460px; overflow-y: auto; margin-top: var(--s2); }
  .list.dim { opacity: 0.5; }
  .foot { margin: var(--s2) 0 0; }
  .empty { padding: var(--s5); }
  .filters { display: flex; flex-wrap: wrap; gap: var(--s2); align-items: center; }
  .filters select { flex: 1 1 140px; }
  select {
    min-width: 0; min-height: 30px; padding: var(--s1) var(--s3); border: 0; border-radius: var(--r-s);
    background: var(--hover); color: var(--text); box-shadow: inset 0 0 0 1px var(--line); font: inherit; font-size: var(--f-s);
  }
  select:focus { outline: none; box-shadow: inset 0 0 0 2px var(--accent); }
  option { background: rgb(var(--base)); color: var(--text); }
  .stats { display: grid; grid-template-columns: repeat(auto-fill, minmax(170px, 1fr)); gap: var(--s3) var(--s4); }
  .stats div { display: grid; gap: 1px; }
  .stats b { font-size: 18px; font-weight: 600; }
  .stats .muted { font-size: var(--f-xs); }
  .card.pad { padding-bottom: var(--s4); }
  .flow { margin-top: var(--s4); }
  .cut { display: grid; grid-template-columns: minmax(120px, 1.2fr) 2fr auto; gap: var(--s3); align-items: center; font-size: var(--f-s); }
  .cut > :first-child { overflow-wrap: anywhere; }
  .track { height: 8px; border-radius: 999px; background: var(--hover); overflow: hidden; }
  .track i { display: block; height: 100%; border-radius: 999px; background: var(--accent); }
  .row.end { justify-content: flex-end; margin-top: var(--s3); }
  .grow { flex: 1; min-width: 200px; margin: 0; }
</style>
