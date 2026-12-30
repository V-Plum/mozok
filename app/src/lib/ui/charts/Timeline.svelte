<script lang="ts">
  // Вісь часу з позначками: що і коли станеться (або сталося). Під курсором — назва й час позначки.
  type Mark = { key: string; t: number; label: string; tone?: "ok" | "warn" | "crit" | "muted" };
  let { marks, t0, span, format, label = "", caption = "", ticks = 6 }: {
    marks: Mark[]; t0: number; span: number; format: (ts: number) => string; label?: string; caption?: string; ticks?: number;
  } = $props();
  let hover = $state("");
  const shown = $derived(marks.filter((m) => m.t >= t0 && m.t <= t0 + span).sort((a, b) => a.t - b.t));
  const at = $derived(shown.find((m) => m.key === hover));
</script>

<div class="tl" role="img" aria-label={label} onpointerleave={() => (hover = "")}>
  <div class="tip muted num">{at ? `${format(at.t)} · ${at.label}` : caption}</div>
  <div class="track">
    <span class="now"></span>
    {#each shown as m, i (m.key)}
      <span class={["mark", m.tone ?? "", { on: hover === m.key }]} style:left={`${((m.t - t0) / span) * 100}%`} style:animation-delay={`${Math.min(i * 25, 500)}ms`}
            onpointerenter={() => (hover = m.key)} role="presentation"><i></i></span>
    {/each}
  </div>
  <div class="axis muted num">
    {#each Array(ticks + 1) as _, i (i)}<span>{format(t0 + (span * i) / ticks)}</span>{/each}
  </div>
</div>

<style>
  .tl { display: grid; gap: 4px; min-width: 0; }
  .tip { font-size: var(--f-xs); min-height: 18px; text-align: right; }
  .track { position: relative; height: 34px; margin: 0 8px; border-bottom: 1px solid var(--line); }
  .now { position: absolute; left: 0; bottom: -4px; width: 7px; height: 7px; margin-left: -4px; border-radius: 50%; background: var(--accent); box-shadow: 0 0 8px var(--accent); }
  .mark { position: absolute; bottom: 0; width: 16px; height: 100%; margin-left: -8px; display: flex; justify-content: center; animation: fadein 500ms var(--ease) both; }
  .mark i { width: 3px; height: 62%; align-self: flex-end; border-radius: 3px 3px 0 0; background: var(--viz-1); opacity: 0.8; transition: height var(--t-fast) var(--ease), opacity var(--t-fast); }
  .mark.on i { height: 100%; opacity: 1; box-shadow: 0 0 10px var(--viz-1); }
  .mark.warn i { background: var(--warn); }
  .mark.crit i { background: var(--crit); }
  .mark.muted i { background: var(--unknown); opacity: 0.5; }
  .axis { display: flex; justify-content: space-between; font-size: 11px; }
</style>
