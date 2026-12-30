<script lang="ts">
  // Лінії з областю під першим рядом: одна вісь, хрестик і підказка з усіма рядами під курсором.
  import { locale } from "$lib/i18n.svelte";

  type Series = { id: string; label: string; color: string; values: (number | null)[] | null | undefined };
  let { series, t0, step, height = 120, format = (v: number) => String(Math.round(v)), min0 = true, label = "" }: {
    series: Series[]; t0: number; step: number; height?: number; format?: (v: number) => string; min0?: boolean; label?: string;
  } = $props();

  let w = $state(600);
  let hover = $state<number | null>(null);
  const PAD = 6;

  const live = $derived(series.filter((s) => s.values?.some((v) => v != null)));
  const n = $derived(Math.max(1, ...live.map((s) => s.values!.length)));
  const range = $derived.by(() => {
    const all = live.flatMap((s) => s.values!.filter((v): v is number => v != null));
    if (!all.length) return [0, 1];
    let lo = Math.min(...all), hi = Math.max(...all);
    if (min0) lo = Math.min(0, lo);
    if (hi - lo < 1e-9) hi = lo + 1;
    return [lo, hi + (hi - lo) * 0.08];
  });
  const x = (i: number) => (n === 1 ? w / 2 : (i / (n - 1)) * w);
  const y = (v: number) => PAD + (1 - (v - range[0]) / (range[1] - range[0])) * (height - PAD * 2);
  // ділянки без прогалин: пропуск у даних розриває лінію, а не з'єднує її через нуль
  function runs(values: (number | null)[]): [number, number][][] {
    const out: [number, number][][] = [];
    let cur: [number, number][] = [];
    values.forEach((v, i) => {
      if (v == null) {
        if (cur.length) out.push(cur);
        cur = [];
      } else cur.push([x(i), y(v)]);
    });
    if (cur.length) out.push(cur);
    return out;
  }
  const line = (pts: [number, number][]) => pts.map(([a, b], i) => `${i ? "L" : "M"}${a.toFixed(1)} ${b.toFixed(1)}`).join("");
  const area = (pts: [number, number][]) => `${line(pts)}L${pts[pts.length - 1][0].toFixed(1)} ${y(Math.max(0, range[0])).toFixed(1)}L${pts[0][0].toFixed(1)} ${y(Math.max(0, range[0])).toFixed(1)}Z`;
  const clock = (i: number) => new Date((t0 + i * step) * 1000).toLocaleTimeString(locale(), { hour: "2-digit", minute: "2-digit" });

  function move(e: PointerEvent) {
    const r = (e.currentTarget as HTMLElement).getBoundingClientRect();
    hover = Math.max(0, Math.min(n - 1, Math.round(((e.clientX - r.left) / r.width) * (n - 1))));
  }
</script>

<div class="chart" bind:clientWidth={w} style:height={`${height}px`} role="img" aria-label={label}
     onpointermove={move} onpointerleave={() => (hover = null)}>
  <svg width={w} {height} viewBox={`0 0 ${w} ${height}`}>
    <defs>
      {#each live as s (s.id)}
        <linearGradient id={`g-${s.id}`} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0" stop-color={s.color} stop-opacity="0.34" />
          <stop offset="1" stop-color={s.color} stop-opacity="0" />
        </linearGradient>
      {/each}
    </defs>
    {#each [0.25, 0.5, 0.75] as g (g)}
      <line class="grid" x1="0" x2={w} y1={PAD + g * (height - PAD * 2)} y2={PAD + g * (height - PAD * 2)} />
    {/each}
    {#each live as s, k (s.id)}
      {#each runs(s.values!) as pts, j (j)}
        {#if k === 0 && pts.length > 1}<path class="fill" d={area(pts)} fill={`url(#g-${s.id})`} />{/if}
        <path class="ln" d={line(pts)} stroke={s.color} pathLength="1" style:animation-delay={`${k * 120}ms`} />
      {/each}
    {/each}
    {#if hover != null}
      <line class="cross" x1={x(hover)} x2={x(hover)} y1="0" y2={height} />
      {#each live as s (s.id)}
        {#if s.values![hover] != null}<circle cx={x(hover)} cy={y(s.values![hover]!)} r="4.5" fill={s.color} class="pt" />{/if}
      {/each}
    {/if}
  </svg>
  {#if hover != null}
    <div class="tip glass-3" style:left={`${Math.min(Math.max(x(hover), 70), w - 70)}px`}>
      <span class="muted num">{clock(hover)}</span>
      {#each live as s (s.id)}
        <span class="r"><i style:background={s.color}></i><b class="num">{s.values![hover] != null ? format(s.values![hover]!) : "—"}</b><span class="muted">{s.label}</span></span>
      {/each}
    </div>
  {/if}
</div>
<div class="axis muted num"><span>{clock(0)}</span><span>{clock(Math.floor((n - 1) / 2))}</span><span>{clock(n - 1)}</span></div>

<style>
  .chart { position: relative; width: 100%; min-width: 0; touch-action: pan-y; }
  svg { position: absolute; inset: 0; display: block; overflow: visible; } /* поза потоком: ширина графіка не розпирає картку */
  .grid { stroke: var(--line); stroke-width: 1; }
  .ln { fill: none; stroke-width: 2; stroke-linecap: round; stroke-linejoin: round; stroke-dasharray: 1; animation: draw 900ms var(--ease) both; }
  .fill { animation: fadein 900ms var(--ease) both; }
  .cross { stroke: var(--faint); stroke-width: 1; stroke-dasharray: 3 3; }
  .pt { stroke: rgb(var(--surface)); stroke-width: 2; }
  .tip {
    position: absolute; top: 4px; transform: translateX(-50%); display: grid; gap: 2px; padding: var(--s2) var(--s3);
    border-radius: var(--r-s); font-size: var(--f-xs); pointer-events: none; white-space: nowrap; z-index: 2;
  }
  .r { display: flex; align-items: center; gap: 6px; }
  .r i { width: 8px; height: 8px; border-radius: 50%; flex: none; }
  .axis { display: flex; justify-content: space-between; font-size: 11px; margin-top: 2px; }
  :global(:root[data-motion="off"]) .ln, :global(:root[data-motion="off"]) .fill { animation: none; }
</style>
