<script lang="ts">
  // Кільце частки 0–100: заповнення анімується, під кільцем м'яке світіння; усередині — вміст (число, підпис).
  import type { Snippet } from "svelte";
  let { value, size = 96, thick = 9, color = "var(--accent)", pulse = false, children }: {
    value: number | null | undefined; size?: number; thick?: number; color?: string; pulse?: boolean; children?: Snippet;
  } = $props();
  const r = $derived((size - thick) / 2);
  const c = $derived(2 * Math.PI * r);
  const part = $derived(Math.max(0, Math.min(100, value ?? 0)) / 100);
</script>

<div class="ring" style:width={`${size}px`} style:height={`${size}px`} style:--c={color}>
  <svg width={size} height={size} viewBox={`0 0 ${size} ${size}`} aria-hidden="true">
    <circle class="track" cx={size / 2} cy={size / 2} {r} stroke-width={thick} />
    {#if value != null}
      <circle class={["glow", { pulse }]} cx={size / 2} cy={size / 2} {r} stroke-width={thick} stroke-dasharray={`${c * part} ${c}`} />
      <circle class="val" cx={size / 2} cy={size / 2} {r} stroke-width={thick} stroke-dasharray={`${c * part} ${c}`} />
    {/if}
  </svg>
  <div class="in">{@render children?.()}</div>
</div>

<style>
  .ring { position: relative; flex: none; }
  svg { transform: rotate(-90deg); overflow: visible; display: block; }
  circle { fill: none; stroke-linecap: round; }
  .track { stroke: var(--hover); }
  .val { stroke: var(--c); transition: stroke-dasharray 900ms var(--ease), stroke 400ms; }
  .glow { stroke: var(--c); filter: blur(7px); opacity: 0.55; transition: stroke-dasharray 900ms var(--ease); }
  .glow.pulse { animation: glowpulse 2.2s ease-in-out infinite; }
  .in { position: absolute; inset: 0; display: grid; place-content: center; justify-items: center; text-align: center; line-height: 1.1; }
  :global(:root[data-motion="off"]) .glow.pulse { animation: none; }
</style>
