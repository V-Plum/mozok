<script lang="ts">
  // Стовпці: ростуть від основи, стовпець під курсором підсвічується, над графіком — його значення.
  type Bar = { key: string | number; value: number; tip: string; tone?: "ok" | "warn" | "crit" | "muted" };
  let { bars, height = 96, color = "var(--viz-1)", label = "", left = "", right = "", caption = "" }: {
    bars: Bar[]; height?: number; color?: string; label?: string; left?: string; right?: string; caption?: string;
  } = $props();
  let hover = $state<number | null>(null);
  const max = $derived(Math.max(1e-9, ...bars.map((b) => b.value)));
</script>

<div class="wrap" role="img" aria-label={label} onpointerleave={() => (hover = null)}>
  <div class="tip muted num">{hover != null && bars[hover] ? bars[hover].tip : caption}</div>
  <div class="bars" style:height={`${height}px`} style:--c={color}>
    {#each bars as b, i (b.key)}
      <div class={["bar", { on: hover === i }]} onpointerenter={() => (hover = i)} role="presentation">
        <i class={[b.tone ?? "", { zero: !b.value }]} style:height={`${Math.max(3, (b.value / max) * 100)}%`} style:animation-delay={`${Math.min(i * 12, 500)}ms`}></i>
      </div>
    {/each}
  </div>
  {#if left || right}<div class="axis muted num"><span>{left}</span><span>{right}</span></div>{/if}
</div>

<style>
  .wrap { display: grid; gap: 4px; min-width: 0; }
  .tip { font-size: var(--f-xs); min-height: 18px; text-align: right; }
  .bars { display: flex; align-items: flex-end; gap: 2px; }
  .bar { flex: 1 1 0; height: 100%; display: flex; align-items: flex-end; min-width: 2px; }
  .bar i {
    display: block; width: 100%; border-radius: 4px 4px 0 0; background: var(--c); opacity: 0.78; transform-origin: bottom;
    animation: grow 600ms var(--ease) both; transition: opacity var(--t-fast), filter var(--t-fast);
  }
  .bar.on i { opacity: 1; filter: drop-shadow(0 0 8px var(--c)); }
  .bar i.zero { background: var(--line); opacity: 1; }
  .bar i.ok { background: var(--ok); }
  .bar i.warn { background: var(--warn); }
  .bar i.crit { background: var(--crit); }
  .bar i.muted { background: var(--unknown); opacity: 0.45; }
  .axis { display: flex; justify-content: space-between; font-size: 11px; }
  :global(:root[data-motion="off"]) .bar i { animation: none; }
</style>
