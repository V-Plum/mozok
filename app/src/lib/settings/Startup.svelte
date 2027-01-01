<script lang="ts">
  // Запуск і вікно: роль цього комп'ютера, автозапуск, що робить закриття вікна.
  import { core } from "$lib/core.svelte";
  import { t } from "$lib/i18n.svelte";
  import { prefs } from "$lib/prefs.svelte";
  import { inShell, isClient, loadMode, openSetup, shell } from "$lib/shell.svelte";
  import Button from "$lib/ui/Button.svelte";
  import Seg from "$lib/ui/Seg.svelte";
  import { autostart, setAutostart } from "./autostart.svelte";

  const linux = $derived(!!shell.mode?.here);
  if (isClient && !shell.mode) loadMode().catch(() => {});
</script>

<article class="card glass-2 rise form" style:--i={1}>
  <h3>{t("Запуск і вікно")}</h3>
  <div class="field">
    <span>{isClient ? t("Цей комп'ютер — клієнт сервера {name}", { name: core.web.host }) : t("Цей комп'ютер — сервер")}</span>
    {#if inShell}<Button onclick={openSetup}>{isClient ? t("Змінити сервер…") : t("Зробити клієнтом…")}</Button>{/if}
  </div>
  <p class="muted">{isClient
    ? linux && location.hostname === "127.0.0.1" ? t("Дім веде служба на цьому ж комп'ютері; тут лише її вікно. Закрите вікно її не зупиняє.") : t("Дім веде сервер, тут лише його вікно. Вихід із меню значка закриває тільки цей застосунок.")
    : t("Тут працюють ядро, вартовий, завдання й агенти. Клієнт — це вікно до Mozok на іншому комп'ютері вашої мережі.")}</p>
  {#if autostart.on !== null}
    <div class="field"><span>{linux ? t("Запускати разом із системою") : t("Запускати разом із Windows")}</span>
      <Seg value={autostart.on} label={t("Автозапуск")} options={[[true, t("Так")], [false, t("Ні")]]}
           onchange={(v: boolean) => setAutostart(v)} />
    </div>
  {/if}
  <div class="field"><span>{t("Запускати згорнутим")}</span>
    <Seg bind:value={prefs.startHidden} label={t("Запускати згорнутим")} options={[[true, t("Так")], [false, t("Ні")]]} />
  </div>
  <p class="muted">{linux ? t("Вікно не відкривається, лише значок у треї. Разом із системою Mozok завжди стартує згорнутим.") : t("Вікно не відкривається, лише значок у треї. Разом із Windows Mozok завжди стартує згорнутим.")}</p>
  <div class="field"><span>{t("Коли закриваю вікно")}</span>
    <Seg bind:value={prefs.closeToTray} label={t("Закриття вікна")}
         options={[[true, t("Сховати в трей")], [false, t("Згорнути на панель задач")]]} />
  </div>
  <p class="muted">{linux ? t("Застосунок працює далі в обох випадках; вийти можна з меню значка в треї. Якщо трея немає, закрите вікно завершує застосунок, а служба працює далі.") : t("Застосунок працює далі в обох випадках; вийти можна з меню значка в треї.")}</p>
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
