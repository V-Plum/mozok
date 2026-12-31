<script lang="ts">
  import { fade, scale } from "svelte/transition";
  import { t } from "$lib/i18n.svelte";
  import type { ActionDef } from "$lib/types";
  import Button from "./Button.svelte";

  let { action, onconfirm, oncancel }: {
    action: ActionDef; onconfirm: () => void; oncancel: () => void;
  } = $props();

  let typed = $state("");
  const dangerous = $derived(action.risk === "dangerous");
  // Телефон сам ставить велику літеру й «розумний» апостроф — порівнюємо без цього.
  const norm = (s: string) => s.trim().toLowerCase().replace(/[’ʼ`‘]/g, "'").replace(/\s+/g, " ");
  const allowed = $derived(!dangerous || norm(typed) === norm(action.target));

  function key(e: KeyboardEvent) {
    if (e.key === "Escape") oncancel();
  }
  // Фокус — у вікні підтвердження, а не на тому, що під ним: інакше Enter натискав би кнопку сторінки. На саме вікно, не на
  // кнопку: випадковий Enter нічого не підтверджує. Tab із вікна не виходить; після закриття фокус вертається.
  function modal(node: HTMLElement) {
    const back = document.activeElement as HTMLElement | null;
    (node.querySelector("input") ?? node).focus({ preventScroll: true });
    return () => { if (!document.activeElement || document.activeElement === document.body || node.contains(document.activeElement)) back?.focus?.({ preventScroll: true }); };
  }
  function trap(e: KeyboardEvent) {
    if (e.key !== "Tab") return;
    const all = [...(e.currentTarget as HTMLElement).querySelectorAll<HTMLElement>("button:not(:disabled), input")];
    const first = all[0], last = all[all.length - 1], at = document.activeElement;
    if (e.shiftKey ? at === first || at === e.currentTarget : at === last) { e.preventDefault(); (e.shiftKey ? last : first)?.focus(); }
  }
</script>

<svelte:window onkeydown={key} />

<div class="scrim" transition:fade={{ duration: 140 }} onclick={oncancel} role="presentation"></div>
<div class="wrap">
  <div class="dialog glass-3" role="alertdialog" aria-modal="true" aria-labelledby="dlg-title" tabindex="-1" {@attach modal} onkeydown={trap}
       transition:scale={{ duration: 180, start: 0.96 }}>
    <h2 id="dlg-title">{action.title}?</h2>
    {#if action.target}<p class="target">{action.target}</p>{/if}
    <p class="muted sum">{action.summary}</p>
    {#if dangerous}
      <label>
        <span class="muted">{t("Щоб підтвердити, введіть «{target}»", { target: action.target })}</span>
        <input bind:value={typed} spellcheck="false" autocapitalize="off" autocorrect="off" autocomplete="off" />
      </label>
    {/if}
    <div class="row">
      <Button kind="ghost" onclick={oncancel}>{t("Скасувати")}</Button>
      <Button kind={dangerous ? "danger" : "accent"} disabled={!allowed} onclick={onconfirm}>
        {action.title}
      </Button>
    </div>
  </div>
</div>

<style>
  .scrim { position: fixed; inset: 0; background: var(--scrim); z-index: 10; }
  .wrap { position: fixed; inset: 0; display: grid; place-items: center; z-index: 11; pointer-events: none; }
  .dialog {
    pointer-events: auto; width: min(440px, calc(100vw - 48px)); padding: var(--s5);
    border-radius: var(--r-l); display: grid; gap: var(--s3); outline: none;
  }
  h2 { font-size: var(--f-l); font-weight: 600; letter-spacing: -0.01em; }
  .target { font-weight: 600; }
  .sum { white-space: pre-line; overflow-wrap: anywhere; max-height: 50vh; overflow-y: auto; }
  label { display: grid; gap: var(--s2); margin-top: var(--s1); }
  input {
    padding: var(--s2) var(--s3); border-radius: var(--r-s); border: 0; background: var(--hover);
    box-shadow: inset 0 0 0 1px var(--line); user-select: text; -webkit-user-select: text;
  }
  .row { display: flex; justify-content: flex-end; gap: var(--s2); margin-top: var(--s3); }
</style>
