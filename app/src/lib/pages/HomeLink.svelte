<script lang="ts">
  // Налаштування → Home Assistant (AH-159): адреса, токен і що ця установка вміє.
  import { onMount } from "svelte";
  import { home, homeConnect, homeFind, isWeb, why } from "$lib/core.svelte";
  import { t } from "$lib/i18n.svelte";
  import type { FoundHome, HomeInfo } from "$lib/types";
  import Button from "$lib/ui/Button.svelte";

  // bare — без власної картки: усередині кроку майстра
  let { toast, bare = false }: { toast: (ok: boolean, text: string) => void; bare?: boolean } = $props();

  let info = $state<HomeInfo | null>(null);
  let editing = $state(false);
  let url = $state("");
  let token = $state("");
  let busy = $state(false);
  let looking = $state(false);
  let found = $state<FoundHome[] | null>(null);
  let error = $state("");

  const open = $derived(!!info && !isWeb && (editing || !info.configured));
  onMount(async () => {
    try {
      info = await home();
      url = info.url;
    } catch {
      info = null; // ядро старіше за цю сторінку або мовчить
    }
  });
  async function look() {
    looking = true;
    try {
      found = await homeFind();
      if (found.length === 1 && !url.trim()) url = found[0].url;
    } catch {
      found = [];
    } finally {
      looking = false;
    }
  }
  async function save(e: Event) {
    e.preventDefault();
    if (busy || !url.trim()) return;
    busy = true;
    error = "";
    try {
      info = await homeConnect({ url: url.trim(), token: token.trim() || undefined });
      url = info.url;
      token = "";
      editing = false;
      toast(true, t("Home Assistant під'єднано: версія {v}.", { v: info.version }));
    } catch (err) {
      error = why(err, t("Ядро не відповіло."));
    } finally {
      busy = false;
    }
  }
</script>

{#if info}
  <article class={bare ? "form bare" : "card glass-2 rise form"}>
    {#if !bare}<h3>Home Assistant</h3>{/if}
    {#if info.configured}
      <div class="field">
        <span class="selectable">{info.name || info.url}
          <span class="muted num">{[info.kind_title, info.version].filter(Boolean).map((x) => "· " + x).join(" ")}</span></span>
        {#if !isWeb && !editing}<Button onclick={() => (editing = true)}>{t("Змінити…")}</Button>{/if}
      </div>
      {#if info.name}<p class="muted selectable">{info.url}</p>{/if}
      {#if info.admin === false}
        <p class="muted">{t("Токен належить звичайному користувачеві: оновлення, перезапуски й перелік інтеграцій потребують адміністратора.")}</p>
      {/if}
      {#if !info.supervisor}
        <p class="muted">{t("У цій установці немає Supervisor, тому додатки й хост звідси не керуються.")}</p>
      {/if}
    {:else if isWeb}
      <p class="muted">{t("Не під'єднано. Адресу й токен вводять у вікні Mozok на сервері.")}</p>
    {/if}
    {#if open}
      <form onsubmit={save}>
        <label class="field"><span>{t("Адреса")}</span>
          <input type="text" bind:value={url} autocomplete="off" spellcheck="false" placeholder="http://homeassistant.local:8123" />
        </label>
        <div class="field">
          <span class="muted">{found === null ? t("Не знаєте адреси?") : found.length ? t("Знайдено в мережі:") : t("У мережі нічого не знайдено: введіть адресу вручну.")}</span>
          <span class="picks">
            {#each found ?? [] as f (f.url)}<Button onclick={() => (url = f.url)}>{f.name} · {f.url.replace(/^https?:\/\//, "")}</Button>{/each}
            <Button busy={looking} onclick={look}>{t("Пошукати")}</Button>
          </span>
        </div>
        <label class="field"><span>{t("Токен доступу")}</span>
          <input type="password" bind:value={token} autocomplete="off" spellcheck="false" placeholder={info.configured ? t("без змін") : ""} />
        </label>
        <p class="muted">{t("У Home Assistant відкрийте свій профіль → «Безпека» → «Довгострокові токени доступу» і створіть токен. Краще — від окремого користувача для Mozok, тоді його дії видно в журналі окремо.")}</p>
        <p class="muted">{t("Токен зберігається у сховищі облікових даних Windows; агенти його не бачать.")}</p>
        {#if error}<p class="error" role="alert">{error}</p>{/if}
        <div class="row">
          <div class="grow"></div>
          {#if info.configured}<Button disabled={busy} onclick={() => { editing = false; error = ""; token = ""; url = info!.url; }}>{t("Скасувати")}</Button>{/if}
          <Button kind="accent" {busy} disabled={!url.trim() || (!info.configured && !token.trim())}>{t("Перевірити й під'єднати")}</Button>
        </div>
      </form>
    {/if}
  </article>
{/if}

<style>
  .card { border-radius: var(--r-m); }
  .form, form { display: grid; gap: var(--s3); }
  .form { padding: var(--s4); }
  .form.bare { padding: 0; }
  h3 { font-size: var(--f-m); font-weight: 600; }
  .field { display: flex; align-items: center; justify-content: space-between; gap: var(--s4); min-height: 32px; flex-wrap: wrap; }
  .picks, .row { display: flex; gap: var(--s2); flex-wrap: wrap; align-items: center; }
  .grow { flex: 1; }
  .error { color: var(--crit); }
  input {
    width: min(340px, 100%); min-height: 32px; padding: var(--s1) var(--s4); border: 0; border-radius: 999px;
    background: var(--hover); color: var(--text); box-shadow: inset 0 0 0 1px var(--line); font: inherit;
    user-select: text; -webkit-user-select: text;
  }
  input:focus { outline: none; box-shadow: inset 0 0 0 2px var(--accent); }
  input::placeholder { color: var(--faint); }
</style>
