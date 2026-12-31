<script lang="ts">
  // «Пульс дому» на «Огляді» (AH-173): живі показники графічно — енергія, батарея, авто, люди, цей комп'ютер, стан за добу.
  import { onMount } from "svelte";
  import { core, vitals as loadVitals } from "$lib/core.svelte";
  import { locale, t } from "$lib/i18n.svelte";
  import type { VitalsInfo } from "$lib/types";
  import Area from "$lib/ui/charts/Area.svelte";
  import Ring from "$lib/ui/charts/Ring.svelte";
  import Strip from "$lib/ui/charts/Strip.svelte";

  let { uptime = "" }: { uptime?: string } = $props();
  let v = $state<VitalsInfo | null>(null);

  async function refresh() {
    if (!core.online) return;
    try {
      v = await loadVitals();
    } catch {}
  }
  $effect(() => {
    if (core.online && !v) refresh();
  });
  onMount(() => {
    const iv = setInterval(refresh, 20000);
    return () => clearInterval(iv);
  });

  const num = (x: number, d = 1) => x.toLocaleString(locale(), { minimumFractionDigits: d, maximumFractionDigits: d });
  const kw = (w: number | null | undefined) => (w == null ? "—" : Math.abs(w) >= 1000 ? num(w / 1000, 2) : num(w, 0));
  const kwUnit = (w: number | null | undefined) => (w != null && Math.abs(w) >= 1000 ? t("кВт") : t("Вт"));
  const watts = (w: number) => (Math.abs(w) >= 1000 ? `${num(w / 1000, 2)} ${t("кВт")}` : `${num(w, 0)} ${t("Вт")}`);
  const gb = (b: number | null | undefined) => (b == null ? "—" : t("{n} ГБ", { n: num(b / 1e9, 0) }));
  const level = (p: number | null | undefined) => (p == null ? "var(--unknown)" : p < 15 ? "var(--crit)" : p < 30 ? "var(--warn)" : "var(--ok)");
  const load = (p: number | null | undefined) => (p == null ? "var(--unknown)" : p > 92 ? "var(--crit)" : p > 80 ? "var(--warn)" : "var(--accent)");
  const stateName = (s: { state: string; problems: number }) =>
    s.state === "ok" ? t("усе гаразд") : s.state === "unknown" ? t("немає даних") : t("проблем: {n}", { n: s.problems });
  const initials = (n: string) => n.split(/\s+/).map((w) => w[0]).slice(0, 2).join("").toUpperCase();
  const charging = $derived(v?.car?.charging === "charging");
  const okShare = $derived.by(() => {
    const h = v?.health ?? [];
    const known = h.filter((s) => s.state !== "unknown");
    const all = known.reduce((a, s) => a + (s.t1 - s.t0), 0);
    return all ? Math.round((known.filter((s) => s.state === "ok").reduce((a, s) => a + (s.t1 - s.t0), 0) / all) * 100) : null;
  });
  const WEATHER: Record<string, () => string> = {
    sunny: () => t("сонячно"), "clear-night": () => t("ясно"), cloudy: () => t("хмарно"), partlycloudy: () => t("мінлива хмарність"), rainy: () => t("дощ"),
    pouring: () => t("злива"), snowy: () => t("сніг"), "snowy-rainy": () => t("мокрий сніг"), fog: () => t("туман"), windy: () => t("вітер"), lightning: () => t("гроза"),
  };
</script>

{#if v}
  <section class="pulse">
    <article class="card glass-2 rise wide" style:--i={1}>
      <header>
        <h3>{t("Стан за добу")}</h3>
        {#if okShare != null}<span class="muted num">{t("усе гаразд {n} % часу", { n: okShare })}</span>{/if}
        {#if uptime}<span class="chip num" title={t("Скільки ядро працює без перезапуску")}><i></i>{t("ядро працює {t}", { t: uptime })}</span>{/if}
      </header>
      <Strip segments={v.health} name={stateName} label={t("Стан за добу")} />
    </article>

    {#if v.power}
      <article class="card glass-2 rise energy" style:--i={2}>
        <header><h3>{t("Енергія")}</h3><span class="live"></span></header>
        <div class="figs">
          <div class="hero"><b class="num">{kw(v.power.load)}</b><small>{kwUnit(v.power.load)}</small><span class="muted">{t("споживання зараз")}</span></div>
          <div class="fig"><i style:background="var(--viz-2)"></i><b class="num">{v.power.grid != null ? watts(v.power.grid) : "—"}</b><span class="muted">{t("з мережі")}</span></div>
          {#if v.power.has_solar}
            <div class="fig"><i style:background="var(--viz-3)"></i><b class="num">{v.power.solar != null ? watts(v.power.solar) : "—"}</b><span class="muted">{t("сонце")}</span></div>
          {/if}
          {#if v.power.load_kwh_24h != null}
            <div class="fig"><b class="num">{num(v.power.load_kwh_24h, 1)} {t("кВт·год")}</b><span class="muted">{t("спожито за добу")}</span></div>
          {/if}
        </div>
        <Area t0={v.t0} step={v.step} height={132} label={t("Потужність за добу")} format={watts}
              series={[{ id: "load", label: t("споживання"), color: "var(--viz-1)", values: v.power.load_series },
                       { id: "grid", label: t("з мережі"), color: "var(--viz-2)", values: v.power.grid_series },
                       { id: "solar", label: t("сонце"), color: "var(--viz-3)", values: v.power.solar_series }]} />
      </article>
    {/if}

    {#if v.battery}
      <article class="card glass-2 rise gauge" style:--i={3}>
        <header><h3>{t("Батарея дому")}</h3></header>
        <Ring value={v.battery.soc} color={level(v.battery.soc)} size={112}>
          <b class="num big">{v.battery.soc != null ? Math.round(v.battery.soc) : "—"}<small>%</small></b>
        </Ring>
        <span class="muted num">{v.battery.power != null && Math.abs(v.battery.power) >= 50 ? watts(Math.abs(v.battery.power)) : t("у спокої")}</span>
        <Area t0={v.t0} step={v.step} height={44} min0 label={t("Заряд за добу")} format={(x) => `${Math.round(x)} %`}
              series={[{ id: "soc", label: t("заряд"), color: level(v.battery.soc), values: v.battery.series }]} />
      </article>
    {/if}

    {#if v.car}
      <article class="card glass-2 rise gauge" style:--i={4}>
        <header><h3>{v.car.name || t("Авто")}</h3>{#if charging}<span class="live"></span>{/if}</header>
        <Ring value={v.car.level} color={level(v.car.level)} size={112} pulse={charging}>
          <b class="num big">{v.car.level != null ? Math.round(v.car.level) : "—"}<small>%</small></b>
        </Ring>
        <span class="muted">{charging ? t("заряджається") : v.car.charging === "complete" ? t("заряджено") : t("не заряджається")}</span>
        <Area t0={v.t0} step={v.step} height={44} min0 label={t("Заряд за добу")} format={(x) => `${Math.round(x)} %`}
              series={[{ id: "car", label: t("заряд"), color: level(v.car.level), values: v.car.series }]} />
      </article>
    {/if}

    {#if v.machine}
      <article class="card glass-2 rise machine" style:--i={5}>
        <header><h3>{t("Цей комп'ютер")}</h3></header>
        <div class="rings">
          <div><Ring value={v.machine.cpu} color={load(v.machine.cpu)} size={72} thick={7}><b class="num">{v.machine.cpu != null ? Math.round(v.machine.cpu) : "—"}<small>%</small></b></Ring><span class="muted">{t("процесор")}</span></div>
          <div><Ring value={v.machine.mem} color={load(v.machine.mem)} size={72} thick={7}><b class="num">{v.machine.mem != null ? Math.round(v.machine.mem) : "—"}<small>%</small></b></Ring><span class="muted">{t("пам'ять")}</span></div>
          <div><Ring value={v.machine.disk} color={load(v.machine.disk)} size={72} thick={7}><b class="num">{v.machine.disk != null ? Math.round(v.machine.disk) : "—"}<small>%</small></b></Ring><span class="muted">{t("диск, вільно {s}", { s: gb(v.machine.disk_free) })}</span></div>
        </div>
        <Area t0={v.machine.t0} step={v.machine.step} height={44} label={t("Процесор за добу")} format={(x) => `${Math.round(x)} %`}
              series={[{ id: "cpu", label: t("процесор"), color: "var(--viz-1)", values: v.machine.cpu_series }]} />
      </article>
    {/if}

    {#if v.people.length || v.lights_on || v.weather}
      <article class="card glass-2 rise home" style:--i={6}>
        <header><h3>{t("Удома")}</h3><span class="muted num">{t("{a} з {b}", { a: v.people.filter((p) => p.home).length, b: v.people.length })}</span></header>
        <div class="people">
          {#each v.people as p (p.name)}
            <span class={["who", { in: p.home }]} title={`${p.name} · ${p.home ? t("удома") : t("не вдома")}`}>{initials(p.name)}</span>
          {/each}
        </div>
        <div class="facts">
          {#if v.lights_on}
            <div class="fact">
              <b class="num">{v.lights_on.on}<small>/ {v.lights_on.total}</small></b>
              <div class="lamps">{#each Array(Math.min(v.lights_on.total, 24)) as _, i (i)}<i class={{ on: i < v.lights_on.on }}></i>{/each}</div>
              <span class="muted">{t("світильників увімкнено")}</span>
            </div>
          {/if}
          {#if v.weather}
            <div class="fact">
              <b class="num">{v.weather.temp != null ? num(v.weather.temp, 1) : "—"}°</b>
              <span class="cond">{WEATHER[v.weather.condition]?.() ?? v.weather.condition}</span>
              {#if v.weather.humidity != null}<span class="muted">{t("вологість {n} %", { n: Math.round(v.weather.humidity) })}</span>{/if}
            </div>
          {/if}
        </div>
      </article>
    {/if}
  </section>
{/if}

<style>
  .pulse { display: grid; grid-template-columns: repeat(12, 1fr); gap: var(--s4); }
  .card { border-radius: var(--r-m); padding: var(--s4); display: grid; grid-template-columns: minmax(0, 1fr); gap: var(--s3); align-content: start; min-width: 0; position: relative; overflow: hidden; }
  .card::before {
    content: ""; position: absolute; inset: 0 0 auto 0; height: 90px; pointer-events: none;
    background: radial-gradient(120% 100% at 0% 0%, color-mix(in oklch, var(--accent) 12%, transparent), transparent 70%);
  }
  .card > * { position: relative; }
  .wide { grid-column: 1 / -1; }
  .energy { grid-column: span 6; }
  .gauge { grid-column: span 3; justify-items: center; text-align: center; }
  .gauge header, .gauge :global(.chart), .gauge :global(.axis) { justify-self: stretch; }
  .machine { grid-column: span 6; }
  .home { grid-column: span 6; }
  header { display: flex; align-items: center; gap: var(--s3); }
  h3 { margin: 0; font-size: var(--f-m); font-weight: 600; flex: 1; text-align: left; }
  .chip { display: inline-flex; align-items: center; gap: 6px; padding: 3px 10px; border-radius: 999px; background: var(--hover); color: var(--muted); font-size: var(--f-xs); white-space: nowrap; }
  .chip i { width: 6px; height: 6px; border-radius: 50%; background: var(--ok); animation: breathe 2s var(--ease) infinite; }
  .live { width: 8px; height: 8px; border-radius: 50%; background: var(--ok); color: var(--ok); animation: breathe 2s var(--ease) infinite; }
  .figs { display: flex; flex-wrap: wrap; align-items: end; gap: var(--s3) var(--s5); }
  .hero { display: grid; grid-template-columns: auto auto; column-gap: 6px; align-items: baseline; }
  .hero b { font-size: 44px; font-weight: 600; letter-spacing: -0.03em; line-height: 1; }
  .hero small { font-size: var(--f-m); color: var(--muted); }
  .hero .muted { grid-column: 1 / -1; font-size: var(--f-xs); }
  .fig { display: grid; grid-template-columns: auto 1fr; column-gap: 6px; align-items: center; }
  .fig i { width: 10px; height: 10px; border-radius: 3px; }
  .fig b { font-size: var(--f-m); font-weight: 600; }
  .fig .muted { grid-column: 1 / -1; font-size: var(--f-xs); }
  .fig:not(:has(i)) b { grid-column: 1 / -1; }
  .big { font-size: 30px; font-weight: 600; letter-spacing: -0.02em; }
  small { font-size: 0.5em; font-weight: 500; color: var(--muted); margin-left: 1px; }
  .rings { display: flex; justify-content: space-around; gap: var(--s3); }
  .rings > div { display: grid; justify-items: center; gap: var(--s2); text-align: center; }
  .rings b { font-size: 17px; font-weight: 600; }
  .rings .muted, .gauge > .muted { font-size: var(--f-xs); }
  .people { display: flex; flex-wrap: wrap; gap: var(--s2); }
  .who {
    width: 34px; height: 34px; border-radius: 50%; display: grid; place-items: center; font-size: var(--f-xs); font-weight: 600;
    background: var(--hover); color: var(--faint); box-shadow: inset 0 0 0 1px var(--line); transition: transform var(--t-fast) var(--ease);
  }
  .who:hover { transform: translateY(-2px); }
  .who.in { background: color-mix(in oklch, var(--ok) 22%, transparent); color: var(--text); box-shadow: inset 0 0 0 2px var(--ok), 0 0 14px color-mix(in oklch, var(--ok) 35%, transparent); }
  /* «Удома»: плитки ділять ширину порівну й тягнуться на всю вільну висоту картки, вміст — по центру */
  .home { grid-template-rows: auto auto 1fr; }
  .facts { display: grid; grid-auto-flow: column; grid-auto-columns: 1fr; gap: var(--s3); min-height: 104px; }
  .fact { display: grid; align-content: center; justify-items: center; gap: 6px; padding: var(--s4) var(--s3); border-radius: var(--r-s); background: var(--hover); text-align: center; }
  .fact b { font-size: 30px; font-weight: 600; letter-spacing: -0.02em; line-height: 1; }
  .fact b small { margin-left: 4px; }
  .fact .muted { font-size: var(--f-xs); }
  .cond { font-size: var(--f-s); }
  .lamps { display: flex; flex-wrap: wrap; justify-content: center; gap: 4px; }
  .lamps i { width: 8px; height: 8px; border-radius: 50%; background: var(--line); }
  .lamps i.on { background: var(--warn); box-shadow: 0 0 8px var(--warn); }
  @media (max-width: 900px) {
    .energy, .machine, .home { grid-column: 1 / -1; }
    .gauge { grid-column: span 6; }
  }
  @media (max-width: 520px) {
    .gauge { grid-column: 1 / -1; }
    header { flex-wrap: wrap; gap: var(--s1) var(--s3); }
    header h3 { white-space: nowrap; }
  }
  :global(:root[data-motion="off"]) .live { animation: none; }
</style>
