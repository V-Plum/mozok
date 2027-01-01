<script lang="ts">
  // Смуга над сторінкою демо (AH-299): тут усе вигадане, і ось як звідси вийти. Лише там, де сторінку віддає саме
  // демо-ядро: вікно розробки, під'єднане до нього, і знімки для README смуги не мають.
  import { core, shutdownCore } from "$lib/core.svelte";
  import { t } from "$lib/i18n.svelte";
  import Button from "./Button.svelte";

  let ending = $state(false);
  let ended = $state(false);
  const shown = $derived(!!core.features?.demo && core.info.url === location.origin);
  async function leave() {
    ending = true;
    try {
      await shutdownCore(true);
      ended = true;
    } catch {
      // ядро не прийняло чи вже зникло: про це скаже core.online
    } finally {
      ending = false;
    }
  }
</script>

{#if shown}
  <div class="demo">
    {#if ended || !core.online}
      <span role="status">{ended ? t("Демо завершено. Цю вкладку можна закрити.") : t("Демо не відповідає або вже завершилось. Запустити його знову можна в Mozok.")}</span>
    {:else}
      <span><b>{t("Демо")}</b> · {t("дім, пристрої й розмови тут вигадані")}</span>
      <Button kind="ghost" busy={ending} onclick={leave}>{t("Вийти з демо")}</Button>
    {/if}
  </div>
{/if}

<style>
  .demo { display: flex; align-items: center; gap: var(--s2); margin: var(--s2) var(--s3) 0; padding: var(--s1) var(--s2) var(--s1) var(--s4); min-height: 44px; border-radius: var(--r-m);
          background: color-mix(in oklch, var(--accent) 14%, transparent); box-shadow: inset 0 0 0 1px color-mix(in oklch, var(--accent) 45%, transparent); }
  span { flex: 1; min-width: 0; }
</style>
