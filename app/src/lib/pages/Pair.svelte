<script lang="ts">
  // Браузер у домашній мережі: перший вхід пристрою за кодом із вікна застосунку.
  import { ApiError, core, pair } from "$lib/core.svelte";
  import { t } from "$lib/i18n.svelte";
  import { isClient, loadMode } from "$lib/shell.svelte";
  import Button from "$lib/ui/Button.svelte";
  import Mark from "$lib/ui/Mark.svelte";

  function guessName(): string {
    const ua = navigator.userAgent;
    const device = /iPhone/.test(ua) ? "iPhone" : /iPad/.test(ua) ? "iPad" : /Android/.test(ua) ? "Android"
      : /Macintosh|Mac OS X/.test(ua) ? "Mac" : /Windows/.test(ua) ? "Windows" : /Linux/.test(ua) ? "Linux" : "";
    const browser = /Edg\//.test(ua) ? "Edge" : /Firefox\//.test(ua) ? "Firefox" : /Chrome\//.test(ua) ? "Chrome"
      : /Safari\//.test(ua) ? "Safari" : "";
    return [device, browser].filter(Boolean).join(" · ");
  }

  let code = $state("");
  let name = $state(guessName());
  // Вікно клієнта знає назву комп'ютера — у списку пристроїв вона зрозуміліша за «Windows · Edge».
  if (isClient) loadMode().then((m) => { if (m.device) name = m.device + " · Mozok"; }).catch(() => {});
  let busy = $state(false);
  let error = $state("");

  const ready = $derived(code.replace(/\D/g, "").length === 6 && name.trim().length > 0);

  async function submit(e: Event) {
    e.preventDefault();
    if (!ready || busy) return;
    busy = true;
    error = "";
    try {
      await pair(code.replace(/\D/g, ""), name.trim());
    } catch (err) {
      error = err instanceof ApiError && err.text ? err.text : t("Ядро не відповіло.");
      code = "";
    } finally {
      busy = false;
    }
  }
</script>

<div class="wrap">
  <form class="card glass-2 rise" onsubmit={submit}>
    <Mark />
    <h1>Mozok</h1>
    <p class="muted">
      {core.web.level === "ask" ? t("Цей пристрій під'єднано лише для запитань до агента: такий рівень дають Home Assistant, сторінок Mozok він не відкриває. Щоб відкрити їх тут, видайте код іншого рівня: Mozok на комп'ютері, Налаштування → Доступ із мережі.") : t("Цей пристрій ще не під'єднано. Відкрийте Mozok на комп'ютері: Налаштування → Доступ із мережі → «Під'єднати пристрій» — і введіть код звідти.")}
    </p>
    <label>
      <span>{t("Код під'єднання")}</span>
      <!-- svelte-ignore a11y_autofocus -->
      <input class="code num" bind:value={code} inputmode="numeric" autocomplete="one-time-code" maxlength="7"
             placeholder="000000" autofocus spellcheck="false" />
    </label>
    <label>
      <span>{t("Назва пристрою")}</span>
      <input bind:value={name} maxlength="40" autocomplete="off" spellcheck="false" />
    </label>
    {#if error}<p class="err" role="alert">{error}</p>{/if}
    <Button kind="accent" {busy} disabled={!ready}>{t("Під'єднати")}</Button>
    <p class="muted small">{t("Що цей пристрій зможе робити, вирішено, коли видавали код: перегляд, дії або повний рівень. Змінити це можна у вікні застосунку на самому комп'ютері.")}</p>
  </form>
</div>

<style>
  .wrap { min-height: 100dvh; display: grid; grid-template-columns: minmax(0, 1fr); place-items: center; padding: var(--s4); }
  .card { width: min(420px, 100%); padding: var(--s6) var(--s5); border-radius: var(--r-l); display: grid; grid-template-columns: minmax(0, 1fr); gap: var(--s4); }
  h1 { font-size: var(--f-l); font-weight: 600; letter-spacing: -0.02em; margin: 0; }
  label { display: grid; grid-template-columns: minmax(0, 1fr); gap: var(--s1); }
  label span { font-size: var(--f-xs); color: var(--muted); }
  input {
    width: 100%; min-height: 44px; padding: var(--s2) var(--s4); border: 0; border-radius: var(--r-m); font-size: 16px;
    background: var(--hover); box-shadow: inset 0 0 0 1px var(--line); user-select: text; -webkit-user-select: text;
  }
  input:focus { outline: none; box-shadow: inset 0 0 0 2px var(--accent); }
  .code { font-size: 26px; letter-spacing: 0.3em; text-align: center; font-weight: 600; }
  .err { color: var(--crit); }
  .small { font-size: var(--f-xs); }
  .card :global(.btn) { min-height: 44px; }
</style>
