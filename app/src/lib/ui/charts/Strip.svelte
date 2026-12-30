<script lang="ts">
  // Стрічка стану за період: відрізки кольором стану, під курсором — час і стан.
  import { locale } from "$lib/i18n.svelte";
  type Seg = { t0: number; t1: number; state: string; problems: number };
  let { segments, name, label = "" }: { segments: Seg[]; name: (s: Seg) => string; label?: string } = $props();
  const span = $derived(segments.length ? segments[segments.length - 1].t1 - segments[0].t0 : 1);
  const hm = (t: number) => new Date(t * 1000).toLocaleTimeString(locale(), { hour: "2-digit", minute: "2-digit" });
</script>

<div class="strip" role="img" aria-label={label}>
  {#each segments as s (s.t0)}
    <span class={["seg", s.state]} style:flex-grow={Math.max(0.002, (s.t1 - s.t0) / span)} title={`${hm(s.t0)}–${hm(s.t1)} · ${name(s)}`}></span>
  {/each}
</div>
{#if segments.length}
  <div class="axis muted num"><span>{hm(segments[0].t0)}</span><span>{hm(segments[segments.length - 1].t1)}</span></div>
{/if}

<style>
  .strip { display: flex; gap: 2px; height: 10px; width: 100%; }
  .seg { flex: 1 1 0; min-width: 2px; border-radius: 4px; background: var(--unknown); opacity: 0.28; transition: transform var(--t-fast) var(--ease), opacity var(--t-fast); transform-origin: center; }
  .seg:hover { transform: scaleY(1.6); }
  .ok { background: var(--ok); opacity: 0.9; }
  .warn { background: var(--warn); opacity: 1; box-shadow: 0 0 10px color-mix(in oklch, var(--warn) 60%, transparent); }
  .crit { background: var(--crit); opacity: 1; box-shadow: 0 0 10px color-mix(in oklch, var(--crit) 60%, transparent); }
  .axis { display: flex; justify-content: space-between; font-size: 11px; margin-top: 3px; }
</style>
