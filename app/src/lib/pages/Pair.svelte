<script lang="ts">
  // Браузер у домашній мережі: перший вхід пристрою за кодом із вікна застосунку.
  import { ApiError, core, pair } from "$lib/core.svelte";
  import { guessName } from "$lib/deviceName";
  import { t } from "$lib/i18n.svelte";
  import { entry } from "$lib/owner.svelte";
  import { isClient, loadMode, openSetup } from "$lib/shell.svelte";
  import Button from "$lib/ui/Button.svelte";
  import EntryCard from "./EntryCard.svelte";

  let code = $state("");
  let name = $state(guessName());
  // Вікно клієнта знає назву комп'ютера — у списку пристроїв вона зрозуміліша за «Windows · Edge».
  let local = $state(false);        // вікно служби на цьому ж комп'ютері: власник входить за паролем адміністратора
  if (isClient) loadMode().then((m) => {
    if (m.device) name = m.device + " · Mozok";
    local = !!m.here?.service && location.hostname === "127.0.0.1";
  }).catch(() => {});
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

<EntryCard onsubmit={submit}>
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
  <p class="muted small">{t("Що цей пристрій зможе робити, вирішено, коли видавали код: перегляд, дії або повний рівень. Змінити це можна на комп'ютері з Mozok або з пристрою власника: Налаштування → Доступ із мережі.")}</p>
  {#if local}<Button kind="ghost" onclick={openSetup}>{t("Увійти за паролем адміністратора")}</Button>
  {:else if core.ownerDoor}<Button kind="ghost" onclick={() => (entry.open = true)}>{t("Я власник")}</Button>{/if}
</EntryCard>
