<script lang="ts">
  // Вхід власника за посиланням із консолі сервера (AH-317).
  import { onDestroy, onMount } from "svelte";
  import { ApiError } from "$lib/core.svelte";
  import { guessName } from "$lib/deviceName";
  import { t } from "$lib/i18n.svelte";
  import { entry, ownerEnter, secretOf } from "$lib/owner.svelte";
  import { isClient, loadMode } from "$lib/shell.svelte";
  import Button from "$lib/ui/Button.svelte";
  import EntryCard from "./EntryCard.svelte";

  let link = $state("");
  let name = $state(guessName());
  let check = $state("");           // цифри, які людина звіряє з консоллю
  let busy = $state(false);
  let error = $state("");
  let here = true;
  onDestroy(() => (here = false));

  const secret = $derived(entry.secret || secretOf(link));

  // Вікно застосунку відкриває посилання саме, щойно людина назвала пароль адміністратора (here.rs): питати ще раз нічого.
  onMount(async () => {
    if (!isClient || !entry.secret) return;
    const device = await loadMode().then((m) => m.device, () => "");
    if (device) name = device + " · Mozok";
    void submit();
  });

  async function submit(e?: Event) {
    e?.preventDefault();
    if (!secret || !name.trim() || busy) return;
    busy = true;
    error = "";
    try {
      await ownerEnter(secret, name.trim(), (c) => (check = c), () => here);
    } catch (err) {
      error = err instanceof ApiError && err.text ? err.text : t("Ядро не відповіло.");
      if (check || (err instanceof ApiError && err.status === 403)) entry.secret = link = "";      // посилання вже не діє: потрібне нове
      check = "";
    } finally {
      busy = false;
    }
  }
  function back() {
    entry.open = false;
    entry.secret = "";
  }
</script>

<EntryCard onsubmit={submit}>
  {#if check}
    <p class="muted">{t("Введіть ці цифри в консолі сервера, де ви отримали посилання.")}</p>
    <p class="code num" role="status">{check}</p>
  {:else}
    <p class="muted">{t("Цей браузер стане пристроєм власника: з нього можна буде змінювати налаштування, а не лише дивитись. Посилання дає команда на сервері: sudo mozok owner.")}</p>
    {#if !entry.secret}
      <label>
        <span>{t("Посилання з консолі")}</span>
        <input bind:value={link} autocomplete="off" spellcheck="false" placeholder="https://…/#owner=…" />
      </label>
    {/if}
    <label>
      <span>{t("Назва пристрою")}</span>
      <input bind:value={name} maxlength="40" autocomplete="off" spellcheck="false" />
    </label>
    {#if error}<p class="err" role="alert">{error}</p>{/if}
    <Button kind="accent" {busy} disabled={!secret || !name.trim()}>{t("Увійти як власник")}</Button>
  {/if}
  <Button kind="ghost" onclick={back}>{t("Скасувати")}</Button>
</EntryCard>
