<script lang="ts">
  // «Введіть PIN власника» (AH-317): з'являється, коли ядро просить його перед зміною; сам запит повторить той, хто питав.
  import { onDestroy } from "svelte";
  import { fade, scale } from "svelte/transition";
  import { ApiError, ownerUnlock } from "$lib/core.svelte";
  import { t } from "$lib/i18n.svelte";
  import { pinDone } from "$lib/ownerPin.svelte";
  import Button from "./Button.svelte";
  import { modal, trap } from "./modal";

  let value = $state("");
  let busy = $state(false);
  let error = $state("");
  let wait = $state(0);
  const tick = setInterval(() => { if (wait > 0) wait -= 1; }, 1000);
  onDestroy(() => clearInterval(tick));

  async function submit(e: Event) {
    e.preventDefault();
    if (busy || wait || !value) return;
    busy = true;
    error = "";
    try {
      pinDone(await ownerUnlock(value));
    } catch (err) {
      value = "";
      error = err instanceof ApiError && err.text ? err.text : t("Ядро не відповіло.");
      wait = err instanceof ApiError ? Number(err.data.wait) || 0 : 0;
    } finally {
      busy = false;
    }
  }
  const close = () => { if (!busy) pinDone(""); };   // PIN уже перевіряють: скасоване запитання не має відкрити права
</script>

<div class="scrim" transition:fade={{ duration: 140 }} onclick={close} role="presentation"></div>
<div class="wrap">
  <div class="dialog glass-3" role="dialog" aria-modal="true" aria-labelledby="pin-title" tabindex="-1" {@attach modal}
        onkeydown={(e) => { trap(e); if (e.key === "Escape") { e.stopPropagation(); close(); } }} transition:scale={{ duration: 180, start: 0.96 }}>
    <form onsubmit={submit}>
      <h2 id="pin-title">{t("PIN власника")}</h2>
      <p class="muted">{t("Потрібен перед змінами. Далі Mozok питатиме його знову після 15 хвилин без змін.")}</p>
      <input type="password" bind:value autocomplete="off" maxlength="64" aria-label={t("PIN власника")} />
      {#if error}<p class="err" role="alert">{error}{wait ? " " + t("Ще {n} с.", { n: wait }) : ""}</p>{/if}
      <p class="muted small">{t("Забули? На сервері: sudo mozok owner --pin")}</p>
      <div class="row">
        <Button kind="ghost" disabled={busy} onclick={close}>{t("Скасувати")}</Button>
        <Button kind="accent" {busy} disabled={!value || wait > 0}>{t("Продовжити")}</Button>
      </div>
    </form>
  </div>
</div>

<style>
  .scrim { position: fixed; inset: 0; background: var(--scrim); z-index: 30; }
  .wrap { position: fixed; inset: 0; display: grid; place-items: center; z-index: 31; pointer-events: none; }
  .dialog {
    pointer-events: auto; width: min(400px, calc(100vw - 48px)); padding: var(--s5);
    border-radius: var(--r-l); outline: none;
  }
  form { display: grid; gap: var(--s3); }
  h2 { font-size: var(--f-l); font-weight: 600; letter-spacing: -0.01em; }
  .small { font-size: var(--f-xs); }
  .err { color: var(--crit); }
  input {
    min-height: 40px; padding: var(--s2) var(--s4); border: 0; border-radius: 999px; background: var(--hover); color: var(--text); font: inherit;
    box-shadow: inset 0 0 0 1px var(--line); user-select: text; -webkit-user-select: text;
  }
  input:focus { outline: none; box-shadow: inset 0 0 0 2px var(--accent); }
  .row { display: flex; justify-content: flex-end; gap: var(--s2); margin-top: var(--s2); }
</style>
