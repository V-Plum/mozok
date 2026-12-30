<script lang="ts">
  // Одне ціле, поділене на частини: смуга з проміжками й легенда зі значеннями (колір — лише мітка поруч із текстом).
  type Part = { key: string; label: string; value: number; color: string };
  let { parts, format = (v: number) => String(v), label = "", thick = 14 }: {
    parts: Part[]; format?: (v: number) => string; label?: string; thick?: number;
  } = $props();
  let hover = $state("");
  const shown = $derived(parts.filter((p) => p.value > 0));
  const total = $derived(shown.reduce((a, p) => a + p.value, 0) || 1);
</script>

<div class="stack" role="img" aria-label={label}>
  <div class="bar" style:height={`${thick}px`}>
    {#each shown as p, i (p.key)}
      <span class={{ dim: hover && hover !== p.key }} style:flex-grow={p.value / total} style:background={p.color} style:animation-delay={`${i * 60}ms`}
            onpointerenter={() => (hover = p.key)} onpointerleave={() => (hover = "")} role="presentation"></span>
    {/each}
  </div>
  <div class="legend">
    {#each shown as p (p.key)}
      <span class={["item", { dim: hover && hover !== p.key }]} onpointerenter={() => (hover = p.key)} onpointerleave={() => (hover = "")} role="presentation">
        <i style:background={p.color}></i><b class="num">{format(p.value)}</b><span class="muted">{p.label} · {Math.round((p.value / total) * 100)} %</span>
      </span>
    {/each}
  </div>
</div>

<style>
  .stack { display: grid; gap: var(--s3); min-width: 0; }
  .bar { display: flex; gap: 2px; width: 100%; }
  .bar span { flex: 1 1 0; min-width: 3px; border-radius: 4px; transform-origin: left; animation: fadein 600ms var(--ease) both; transition: opacity var(--t-fast), filter var(--t-fast); }
  .bar span:hover { filter: brightness(1.15); }
  .dim { opacity: 0.35; }
  .legend { display: flex; flex-wrap: wrap; gap: var(--s2) var(--s4); }
  .item { display: inline-flex; align-items: center; gap: 6px; font-size: var(--f-xs); transition: opacity var(--t-fast); }
  .item i { width: 10px; height: 10px; border-radius: 3px; flex: none; }
  .item b { font-size: var(--f-s); font-weight: 600; }
</style>
