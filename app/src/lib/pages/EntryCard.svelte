<script lang="ts">
  // Картка входу посеред екрана: спільна для коду під'єднання й для власника.
  import type { Snippet } from "svelte";
  import Mark from "$lib/ui/Mark.svelte";
  let { onsubmit, children }: { onsubmit: (e: Event) => void; children: Snippet } = $props();
</script>

<div class="wrap">
  <form class="card glass-2 rise" {onsubmit}>
    <Mark />
    <h1>Mozok</h1>
    {@render children()}
  </form>
</div>

<style>
  .wrap { min-height: 100dvh; display: grid; grid-template-columns: minmax(0, 1fr); place-items: center; padding: var(--s4); }
  .card { width: min(420px, 100%); padding: var(--s6) var(--s5); border-radius: var(--r-l); display: grid; grid-template-columns: minmax(0, 1fr); gap: var(--s4); }
  h1 { font-size: var(--f-l); font-weight: 600; letter-spacing: -0.02em; margin: 0; }
  .card :global(label) { display: grid; grid-template-columns: minmax(0, 1fr); gap: var(--s1); }
  .card :global(label span) { font-size: var(--f-xs); color: var(--muted); }
  .card :global(input) {
    width: 100%; min-height: 44px; padding: var(--s2) var(--s4); border: 0; border-radius: var(--r-m); font-size: 16px;
    background: var(--hover); box-shadow: inset 0 0 0 1px var(--line); user-select: text; -webkit-user-select: text;
  }
  .card :global(input:focus) { outline: none; box-shadow: inset 0 0 0 2px var(--accent); }
  .card :global(.code) { font-size: 26px; letter-spacing: 0.3em; text-align: center; font-weight: 600; }
  .card :global(.err) { color: var(--crit); }
  .card :global(.small) { font-size: var(--f-xs); }
  .card :global(.btn) { min-height: 44px; }
</style>
