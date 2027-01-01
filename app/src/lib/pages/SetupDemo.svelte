<script lang="ts">
  // Майстер: «Спробувати без Home Assistant» (AH-299). Демо живе у власному процесі й відкривається у браузері;
  // адресу з токеном знає лише ядро, тож і відкриває її воно.
  import { onDestroy } from "svelte";
  import { setupDo, why } from "$lib/core.svelte";
  import { lang, t } from "$lib/i18n.svelte";
  import type { SetupInfo } from "$lib/types";
  import Button from "$lib/ui/Button.svelte";

  let { demo, onchange }: { demo: NonNullable<SetupInfo["demo"]>; onchange: (next?: SetupInfo) => void | Promise<void> } = $props();
  let busy = $state("");
  let error = $state("");

  // Запуск триває кілька секунд: питаємо частіше, ніж це робить сам майстер.
  let timer: ReturnType<typeof setInterval> | undefined;
  $effect(() => {
    clearInterval(timer);
    if (demo.state === "starting") timer = setInterval(() => onchange(), 1500);
  });
  onDestroy(() => clearInterval(timer));

  async function act(action: "demo" | "demo_open" | "demo_stop") {
    busy = action;
    error = "";
    try {
      await onchange(await setupDo(action, action === "demo" ? { lang: lang() } : {}));
    } catch (e) {
      error = why(e, t("Ядро не відповіло."));
    } finally {
      busy = "";
    }
  }
</script>

<article class="card glass-2 rise">
  <div class="it">
    <h3>{demo.state === "on" ? t("Демо працює") : t("Спробувати без Home Assistant")}</h3>
    <p class="muted" aria-live="polite">
      {demo.state === "on"
        ? t("Вигаданий дім відкрито у браузері. Ваших налаштувань він не торкається.")
        : demo.state === "starting"
          ? t("Запускаю вигаданий дім. За кілька секунд він відкриється у браузері.")
          : t("Подивіться Mozok на вигаданому домі: сторінка відкриється у браузері, ваших налаштувань демо не торкається.")}
    </p>
    {#if error || demo.error}<p class="error" role="alert">{error || demo.error}</p>{/if}
  </div>
  <div class="row">
    {#if demo.state === "off"}
      <Button busy={busy === "demo"} onclick={() => act("demo")}>{t("Запустити демо")}</Button>
    {:else}
      {#if demo.state === "on"}<Button busy={busy === "demo_open"} onclick={() => act("demo_open")}>{t("Відкрити")}</Button>{/if}
      <Button kind="ghost" busy={busy === "demo_stop"} onclick={() => act("demo_stop")}>{t("Закінчити демо")}</Button>
    {/if}
  </div>
</article>

<style>
  .card { border-radius: var(--r-m); padding: var(--s4); display: flex; align-items: center; gap: var(--s3); flex-wrap: wrap; }
  .it { flex: 1 1 240px; min-width: 0; display: grid; gap: var(--s1); }
  h3 { font-size: var(--f-m); font-weight: 600; }
  .row { display: flex; gap: var(--s2); flex-wrap: wrap; }
  .error { color: var(--crit); }
</style>
