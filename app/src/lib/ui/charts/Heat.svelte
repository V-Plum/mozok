<script lang="ts">
  // Теплова карта: рядки × стовпці, насиченість одного кольору = величина; під курсором — значення клітинки.
  let { rows, cols, values, tip, label = "", caption = "" }: {
    rows: string[]; cols: string[]; values: (number | null)[][]; tip: (r: number, c: number, v: number | null) => string; label?: string; caption?: string;
  } = $props();
  let hover = $state("");
  // Шкала від найменшого до найбільшого значення: у рівному потоці різниця між годинами інакше не читається.
  const flat = $derived(values.flat().filter((v): v is number => v != null && v > 0));
  const max = $derived(Math.max(1, ...flat));
  const min = $derived(flat.length > 1 ? Math.min(...flat) : 0);
  const alpha = (v: number | null | undefined) => (v ? 0.14 + 0.86 * ((v - min) / Math.max(1, max - min)) : 0);
</script>

<div class="heat" role="img" aria-label={label} onpointerleave={() => (hover = "")}>
  <div class="tip muted num">{hover || caption}</div>
  <div class="grid" style:grid-template-columns={`auto repeat(${cols.length}, minmax(0, 1fr))`}>
    {#each rows as r, i (i)}
      <span class="rl muted">{r}</span>
      {#each cols as _, j (j)}
        <span class={["cell", { none: values[i]?.[j] == null }]} style:--a={alpha(values[i]?.[j])}
              style:animation-delay={`${Math.min((i * cols.length + j) * 3, 500)}ms`}
              onpointerenter={() => (hover = tip(i, j, values[i]?.[j] ?? null))} role="presentation"></span>
      {/each}
    {/each}
    <span></span>
    {#each cols as c, j (j)}<span class="cl muted num">{j % 3 === 0 ? c : ""}</span>{/each}
  </div>
</div>

<style>
  .heat { display: grid; gap: 4px; min-width: 0; }
  .tip { font-size: var(--f-xs); min-height: 18px; text-align: right; }
  .grid { display: grid; gap: 3px; align-items: center; }
  .rl { font-size: 11px; padding-right: var(--s2); white-space: nowrap; }
  .cl { font-size: 10px; text-align: left; }
  .cell {
    height: 18px; border-radius: 4px; background: color-mix(in oklch, var(--viz-1) calc(var(--a) * 100%), var(--hover));
    animation: fadein 500ms var(--ease) both; transition: transform var(--t-fast) var(--ease);
  }
  .cell:hover { transform: scale(1.25); box-shadow: 0 0 10px color-mix(in oklch, var(--viz-1) 60%, transparent); }
  .cell.none { background: transparent; box-shadow: inset 0 0 0 1px var(--line); }
</style>
