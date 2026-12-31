<script lang="ts">
  // Аркуш знизу для вузького екрана: перелік або параметри, які на широкому стоять просто на сторінці.
  import type { Snippet } from "svelte";
  import { fade, fly } from "svelte/transition";
  import { t } from "$lib/i18n.svelte";
  import { prefs } from "$lib/prefs.svelte";

  let { title, onclose, children }: { title: string; onclose: () => void; children: Snippet } = $props();
  const d = $derived(prefs.motion ? 200 : 0);
  function modal(node: HTMLElement) {          // фокус — в аркуш і назад, Tab з нього не виходить
    const back = document.activeElement as HTMLElement | null;
    node.focus({ preventScroll: true });
    return () => { if (!document.activeElement || document.activeElement === document.body || node.contains(document.activeElement)) back?.focus?.({ preventScroll: true }); };
  }
  function key(e: KeyboardEvent) {
    if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); onclose(); return; }
    if (e.key !== "Tab") return;
    const all = [...(e.currentTarget as HTMLElement).querySelectorAll<HTMLElement>("button:not(:disabled), select:not(:disabled), input:not(:disabled), a[href]")];
    const first = all[0], last = all[all.length - 1], at = document.activeElement;
    if (!first) { e.preventDefault(); return; }
    if (e.shiftKey ? at === first || at === e.currentTarget : at === last) { e.preventDefault(); (e.shiftKey ? last : first).focus(); }
  }
</script>

<div class="scrim" role="presentation" onclick={onclose} transition:fade={{ duration: d }}></div>
<div class="sheet glass-3" role="dialog" aria-modal="true" aria-label={title} tabindex="-1" {@attach modal} onkeydown={key} transition:fly={{ y: 40, duration: d }}>
  <div class="top"><h3>{title}</h3><button onclick={onclose} aria-label={t("Закрити")}>×</button></div>
  <div class="body">{@render children()}</div>
</div>

<style>
  .scrim { position: fixed; inset: 0; z-index: 32; background: var(--scrim); }
  .sheet {
    position: fixed; z-index: 33; left: var(--s2); right: var(--s2); bottom: calc(var(--s2) + env(safe-area-inset-bottom)); max-width: 560px; margin: 0 auto;
    max-height: calc(100dvh - 72px); display: flex; flex-direction: column; border-radius: var(--r-l); outline: none; background: rgb(var(--surface) / 0.98);
  }
  .top { display: flex; align-items: center; justify-content: space-between; padding: var(--s3) var(--s3) var(--s1) var(--s5); }
  h3 { font-size: var(--f-m); font-weight: 600; }
  .top button { width: 44px; height: 44px; border: 0; border-radius: 50%; background: none; color: var(--muted); font-size: 22px; line-height: 1; }
  .body { overflow-y: auto; overscroll-behavior: contain; padding: 0 var(--s3) var(--s3); }
</style>
