<script lang="ts">
  import type { Health } from "$lib/types";
  let { state, size = "m" }: { state: Health; size?: "s" | "m" | "l" } = $props();
</script>

<span class={["dot", state, size]} aria-hidden="true"></span>

<style>
  .dot {
    flex: none;
    border-radius: 50%;
    background: currentColor;
    color: var(--unknown);
    transition: color 400ms var(--ease);
  }
  .s { width: 7px; height: 7px; }
  .m { width: 10px; height: 10px; }
  .l { width: 18px; height: 18px; box-shadow: 0 0 0 6px color-mix(in oklch, currentColor 18%, transparent); }
  .ok { color: var(--ok); }
  .warn { color: var(--warn); }
  .crit { color: var(--crit); }
  .l.warn, .l.crit { animation: breathe 3.2s ease-in-out infinite; }
  :global(:root[data-motion="off"]) .l { animation: none; }
</style>
