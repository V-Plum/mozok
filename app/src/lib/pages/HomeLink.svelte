<script lang="ts">
  // Налаштування → Home Assistant (AH-159, AH-217): адреса, вхід через браузер або токен і що ця установка вміє.
  import { onDestroy, onMount } from "svelte";
  import { home, homeConnect, homeFind, homeLogin, homeLoginState, isWeb, remote, why } from "$lib/core.svelte";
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
  let manual = $state(isWeb);                       // вставити токен рукою; з браузера — лише так: сторінка входу відкрилась би на сервері
  let waiting = $state<{ open: string; opened?: boolean } | null>(null); // вхід триває у браузері
  let timer: ReturnType<typeof setTimeout> | undefined;
  let gone = false;

  const open = $derived(!!info && !remote() && (editing || !info.configured));
  onMount(async () => {
    try {
      const r = remote() ? null : await homeLoginState().catch(() => null); // вхід почато, а сторінку відкрили наново
      const h = await home();
      if (gone) return;
      info = h;
      url = r?.url ?? h.url;
      if (r?.state === "waiting" || r?.state === "checking") {
        editing = true;
        waiting = { open: r.open ?? "" };
        timer = setTimeout(watch, 1000);
      } else if (r?.state === "error") {
        error = r.error;
      }
    } catch {
      info = null; // ядро старіше за цю сторінку або мовчить
    }
  });
  onDestroy(() => {
    gone = true;
    clearTimeout(timer); // сам вхід триває: у майстрі крок може перемкнутись, поки людина в браузері
  });
  function connected(h: HomeInfo) {
    info = h;
    url = h.url;
    token = "";
    editing = false;
    manual = isWeb;
    toast(true, t("Home Assistant під'єднано: версія {v}.", { v: h.version }));
  }
  async function login() {
    if (busy || !url.trim()) return;
    busy = true;
    error = "";
    try {
      const r = await homeLogin({ url: url.trim() });
      waiting = { open: r.open ?? "", opened: !!r.opened };
      if (!gone) timer = setTimeout(watch, 1000);
    } catch (err) {
      error = why(err, t("Ядро не відповіло."));
    } finally {
      busy = false;
    }
  }
  async function watch() {
    let next = 1000;
    try {
      const r = await homeLoginState();
      if (gone || !waiting) return;
      if (r.state === "done") {
        const h = await home();
        waiting = null;
        return connected(h);
      }
      if (r.state === "error" || r.state === "none") {
        waiting = null;
        error = r.error || t("Вхід перервано. Почніть ще раз.");
        return;
      }
    } catch {
      next = 3000; // ядро мовчить: спитаємо ще
    }
    if (!gone && waiting) timer = setTimeout(watch, next);
  }
  async function stop() {
    clearTimeout(timer);
    waiting = null;
    try {
      await homeLogin({ cancel: true });
      info = await home(); // вхід міг завершитись саме в цю мить
    } catch {
      // ядро мовчить: слухач сам закриється за 10 хвилин
    }
  }
  async function look() {
    looking = true;
    error = "";
    try {
      found = await homeFind();
      if (found.length === 1 && !url.trim()) url = found[0].url;
    } catch (err) {
      found = null;
      error = why(err, t("Ядро не відповіло."));
    } finally {
      looking = false;
    }
  }
  async function save(e: Event) {
    e.preventDefault();
    if (!manual) return login();
    if (busy || !url.trim()) return;
    busy = true;
    error = "";
    try {
      connected(await homeConnect({ url: url.trim(), token: token.trim() || undefined }));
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
        {#if !remote() && !editing}<Button onclick={() => (editing = true)}>{t("Змінити…")}</Button>{/if}
      </div>
      {#if info.name}<p class="muted selectable">{info.url}</p>{/if}
      {#if info.refused && !editing}<p class="error" role="alert">{info.refused}</p>{/if}
      {#if info.admin === false}
        <p class="muted">{t("Mozok увійшов як звичайний користувач: оновлення, перезапуски й перелік інтеграцій потребують адміністратора.")}</p>
      {/if}
      {#if !info.supervisor}
        <p class="muted">{t("У цій установці немає Supervisor, тому додатки й хост звідси не керуються.")}</p>
      {/if}
    {:else if remote()}
      <p class="muted">{t("Не під'єднано. Під'єднують його у вікні Mozok на сервері.")}</p>
    {/if}
    {#if open && waiting}
      <p role="status">{t("Увійдіть у Home Assistant у браузері, що відкрився, і дозвольте доступ для Mozok.")}</p>
      <p class="muted">{t("Сторінка не відкрилась або ви її закрили? Скопіюйте посилання й відкрийте на цьому комп'ютері:")}</p>
      <p class="muted selectable link">{waiting.open}</p>
      <p class="muted">{t("Дозвіл покаже адресу http://127.0.0.1 — це Mozok на цьому комп'ютері.")}</p>
      <div class="row"><div class="grow"></div><Button onclick={stop}>{t("Скасувати")}</Button></div>
    {:else if open}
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
        {#if manual}
        <label class="field"><span>{t("Токен доступу")}</span>
          <input type="password" bind:value={token} autocomplete="off" spellcheck="false" placeholder={info.configured ? t("без змін") : ""} />
        </label>
        <p class="muted">{t("У Home Assistant відкрийте свій профіль → «Безпека» → «Довгострокові токени доступу» і створіть токен. Краще — від окремого користувача для Mozok, тоді його дії видно в журналі окремо.")}</p>
        <p class="muted">{t("Токен зберігається у сховищі облікових даних Windows; агенти його не бачать.")}</p>
        {:else}
          <p class="muted">{t("Відкриється сторінка входу вашого Home Assistant: пароль ви вводите там, Mozok його не бачить. Потрібен адміністратор. Окремий користувач для Mozok — краще: тоді його дії видно в журналі окремо.")}</p>
        {/if}
        {#if error}<p class="error" role="alert">{error}</p>{/if}
        <div class="row">
          {#if !isWeb}<Button kind="ghost" disabled={busy} onclick={() => { manual = !manual; error = token = ""; }}>{manual ? t("Увійти через браузер") : t("Вставити токен")}</Button>{/if}
          <div class="grow"></div>
          {#if info.configured}<Button disabled={busy} onclick={() => { editing = false; manual = isWeb; error = ""; token = ""; url = info!.url; }}>{t("Скасувати")}</Button>{/if}
          <Button kind="accent" {busy} disabled={!url.trim() || (manual && !info.configured && !token.trim())}>{manual ? t("Перевірити й під'єднати") : t("Увійти через браузер")}</Button>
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
  .link { overflow-wrap: anywhere; }
  .error { color: var(--crit); }
  input {
    width: min(340px, 100%); min-height: 32px; padding: var(--s1) var(--s4); border: 0; border-radius: 999px;
    background: var(--hover); color: var(--text); box-shadow: inset 0 0 0 1px var(--line); font: inherit;
    user-select: text; -webkit-user-select: text;
  }
  input:focus { outline: none; box-shadow: inset 0 0 0 2px var(--accent); }
  input::placeholder { color: var(--faint); }
</style>
