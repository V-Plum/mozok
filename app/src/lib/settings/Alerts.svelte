<script module lang="ts">
  let webNotify = $state(typeof Notification !== "undefined" && isSecureContext ? Notification.permission : "denied");
</script>

<script lang="ts">
  // Сповіщення: тиша, системні сповіщення, Telegram.
  import { core } from "$lib/core.svelte";
  import { t } from "$lib/i18n.svelte";
  import { prefs } from "$lib/prefs.svelte";
  import { inShell } from "$lib/shell.svelte";
  import { mute, muteText } from "$lib/shell/mute.svelte";
  import Button from "$lib/ui/Button.svelte";
  import Seg from "$lib/ui/Seg.svelte";
  import Telegram from "./Telegram.svelte";

  let { toast, onrequest }: { toast: (ok: boolean, text: string) => void; onrequest: (id: string) => void } = $props();

  const st = $derived(core.state);
</script>

<article class="card glass-2 rise form" style:--i={2}>
  <h3>{t("Сповіщення")}</h3>
  <div class="field"><span>{muteText()}</span>
    {#if st?.mute.active}
      <Button onclick={() => mute(null)}>{t("Увімкнути")}</Button>
    {:else}
      <Button onclick={() => mute(60)}>{t("Без сповіщень на годину")}</Button>
    {/if}
  </div>
  <div class="field"><span>{t("Системні сповіщення")}</span>
    <Seg bind:value={prefs.osNotify} label={t("Системні сповіщення")}
         options={[["all", t("Запити й завершені ходи")], ["asks", t("Лише запити агентів")], ["off", t("Вимкнено")]]} />
  </div>
  <p class="muted">{t("Коли вікно Mozok не перед очима: агент просить дозволу або закінчив хід. Усе це завжди є у «Вхідних».")}</p>
  {#if !inShell && webNotify === "default" && prefs.osNotify !== "off"}
    <div class="field"><span>{t("Браузер ще не має дозволу показувати сповіщення")}</span>
      <Button onclick={() => Notification.requestPermission().then((p) => (webNotify = p))}>{t("Дозволити")}</Button></div>
  {/if}
  <Telegram {toast} {onrequest} />
</article>

<style>
  h3 { font-size: var(--f-m); font-weight: 600; }
  .card { border-radius: var(--r-m); overflow: hidden; }
  .form { padding: var(--s4); display: grid; grid-template-columns: minmax(0, 1fr); gap: var(--s3); }
  .field { display: flex; align-items: center; justify-content: space-between; gap: var(--s4); min-height: 32px; }
  @media (max-width: 760px) {
    .field { flex-wrap: wrap; }
  }
</style>
