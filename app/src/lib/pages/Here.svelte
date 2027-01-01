<script lang="ts">
  // Кроки встановлення служби й входу власника на цьому комп'ютері (AH-322): частина картки Connect.
  import { answer, here, hereStop, keySaved } from "$lib/here.svelte";
  import { t } from "$lib/i18n.svelte";
  import Button from "$lib/ui/Button.svelte";

  let one = $state("");
  let two = $state("");
  let old = $state("");
  let copied = $state(false);
  const fits = $derived(one.length >= 6 && one.length <= 64);

  function pin(e: Event) {
    e.preventDefault();
    if (!fits || one !== two) return;
    void answer({ pin: one });
    one = two = "";
  }
  function restore(e: Event) {
    e.preventDefault();
    if (!old.trim()) return;
    void answer({ key: old.trim() });
    old = "";
  }
  async function copy() {
    copied = await navigator.clipboard.writeText(here.key).then(() => true, () => false);
  }
</script>

{#if here.step === "password"}
  <h2>{t("Система питає пароль адміністратора")}</h2>
  <p class="muted">{t("Хто його знає, той і власник Mozok на цьому комп'ютері. Саме вікно пароля не бачить.")}</p>
{:else if here.step === "key"}
  <h2>{t("Збережіть ключ відновлення")}</h2>
  <p class="muted">{t("Без нього паролі, які зберігає Mozok, не відкрити з копії. Тримайте його не на цьому комп'ютері. Більше Mozok його не покаже.")}</p>
  <p class="secret num selectable">{here.key}</p>
  <div class="row">
    <Button onclick={copy}>{copied ? t("Скопійовано") : t("Копіювати")}</Button>
    <Button kind="accent" onclick={keySaved}>{t("Ключ збережено")}</Button>
  </div>
{:else if here.step === "old"}
  <form onsubmit={restore}>
    <h2>{t("Тут уже є паролі Mozok")}</h2>
    <p class="muted">{t("Їх відкриває ключ відновлення, який Mozok показав, коли його встановлювали.")}</p>
    <label>
      <span>{t("Ключ відновлення")}</span>
      <!-- svelte-ignore a11y_autofocus -->
      <input bind:value={old} autofocus autocomplete="off" spellcheck="false" />
    </label>
    {#if here.wrong}<p class="err" role="alert">{t("Цей ключ не відкриває паролів.")}</p>{/if}
    <div class="row">
      <Button onclick={hereStop}>{t("Скасувати")}</Button>
      <Button kind="accent" disabled={!old.trim()}>{t("Далі")}</Button>
    </div>
  </form>
{:else if here.step === "pin"}
  <form onsubmit={pin}>
    <h2>{t("Виберіть PIN власника")}</h2>
    <p class="muted">{t("Mozok питатиме його перед важливими змінами. Від 6 знаків.")}</p>
    <label>
      <span>{t("PIN")}</span>
      <!-- svelte-ignore a11y_autofocus -->
      <input type="password" bind:value={one} autofocus autocomplete="new-password" maxlength="64" />
    </label>
    <label>
      <span>{t("Ще раз")}</span>
      <input type="password" bind:value={two} autocomplete="new-password" maxlength="64" />
    </label>
    {#if two && one !== two && two.length >= one.length}<p class="err" role="alert">{t("PIN не збігається.")}</p>{/if}
    <div class="row">
      <Button onclick={hereStop}>{t("Скасувати")}</Button>
      <Button kind="accent" disabled={!fits || one !== two}>{t("Далі")}</Button>
    </div>
  </form>
{:else}
  <h2 role="status">{here.text || t("Готую Mozok…")}</h2>
  <p class="muted">{t("Це може тривати кілька хвилин. Вікно відкриє Mozok саме.")}</p>
{/if}

<style>
  h2 { font-size: var(--f-m); font-weight: 600; margin: 0; }
  p { margin: 0; }
  form { display: grid; gap: var(--s4); }
  label { display: grid; gap: var(--s1); }
  label span { font-size: var(--f-xs); color: var(--muted); }
  input {
    min-height: 40px; padding: var(--s2) var(--s4); border: 0; border-radius: var(--r-m); width: 100%;
    background: var(--hover); box-shadow: inset 0 0 0 1px var(--line); user-select: text; -webkit-user-select: text;
  }
  .secret { padding: var(--s3) var(--s4); border-radius: var(--r-m); background: var(--hover); font-size: var(--f-m); font-weight: 600; letter-spacing: 0.04em; }
  .err { color: var(--crit); font-size: var(--f-s); }
  .row { display: flex; gap: var(--s2); flex-wrap: wrap; justify-content: flex-end; }
</style>
