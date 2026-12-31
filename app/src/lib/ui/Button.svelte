<script lang="ts">
  import type { Snippet } from "svelte";
  let {
    kind = "plain", busy = false, disabled = false, expanded = undefined, label = undefined, onclick, children,
  }: {
    kind?: "plain" | "accent" | "danger" | "ghost";
    busy?: boolean; disabled?: boolean; onclick?: () => void; children: Snippet;
    /** Кнопка розгортає й згортає блок: стан для читачів екрана. */
    expanded?: boolean;
    /** Повна назва для читачів екрана, коли поруч кілька однакових кнопок. */
    label?: string;
  } = $props();
</script>

<button class={["btn", kind, { busy }]} type={onclick ? "button" : "submit"} disabled={disabled || busy} {onclick} aria-busy={busy} aria-expanded={expanded} aria-label={label}>
  <span class="label">{@render children()}</span>
  {#if busy}<span class="spin" aria-hidden="true"></span>{/if}
</button>

<style>
  .btn {
    position: relative; display: inline-flex; align-items: center; justify-content: center;
    padding: var(--s1) var(--s4); min-height: 32px; border: 0; border-radius: 999px;
    background: var(--hover); box-shadow: inset 0 0 0 1px var(--line); white-space: nowrap;
    transition: background var(--t-fast) var(--ease), transform var(--t-fast) var(--ease), opacity var(--t-fast);
  }
  .btn:hover:not(:disabled) { background: color-mix(in srgb, var(--text) 10%, transparent); }
  .btn:active:not(:disabled) { transform: scale(0.98); }
  .btn:disabled { opacity: 0.55; }
  .accent { background: var(--accent); color: var(--on-accent); box-shadow: none; font-weight: 600; }
  .accent:hover:not(:disabled) { background: color-mix(in oklch, var(--accent) 88%, var(--text)); }
  .danger { background: var(--crit); color: #fff; box-shadow: none; font-weight: 600; }
  .danger:hover:not(:disabled) { background: color-mix(in oklch, var(--crit) 88%, #000); }
  .ghost { background: none; box-shadow: none; color: var(--muted); }
  .busy { opacity: 1 !important; }
  .busy .label { visibility: hidden; }  /* ширина кнопки не стрибає */
  .spin {
    position: absolute; width: 14px; height: 14px; border-radius: 50%;
    border: 2px solid currentColor; border-right-color: transparent; animation: spin 700ms linear infinite;
  }
  @media (max-width: 760px) { .btn { min-height: 40px; } }
  @keyframes spin { to { transform: rotate(360deg); } }
</style>
