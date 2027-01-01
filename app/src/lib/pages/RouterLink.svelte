<script lang="ts">
  // Налаштування → Мережа (AH-181): який роутер, його адреса й користувач. Пароль ядро назад не віддає.
  import { onMount } from "svelte";
  import { remote, network, networkFind, networkSet, why } from "$lib/core.svelte";
  import { t } from "$lib/i18n.svelte";
  import type { ActionDef, NetInfo, NetRouter } from "$lib/types";
  import Button from "$lib/ui/Button.svelte";
  import Dialog from "$lib/ui/Dialog.svelte";

  let { toast }: { toast: (ok: boolean, text: string) => void } = $props();

  let info = $state<NetInfo | null>(null);
  let editing = $state<string | null>(null); // id роутера або "new"
  let type = $state("");
  let url = $state("");
  let user = $state("");
  let password = $state("");
  let busy = $state(false);
  let looking = $state(false);
  let found = $state<{ url: string; type: string | null }[] | null>(null);
  let error = $state("");
  let ask = $state<NetRouter | null>(null);

  const kind = $derived(info?.types.find((x) => x.id === type));
  const askDef = $derived<ActionDef | null>(ask && { id: "net.forget", title: t("Від'єднати роутер"), risk: "confirm", target: ask.name, running: false,
    summary: t("Mozok забуде адресу й пароль. На самому роутері нічого не зміниться.") });
  onMount(async () => {
    try {
      info = await network();
    } catch {
      info = null; // ядро старіше за цю сторінку або мовчить
    }
  });
  function edit(r: NetRouter | null) {
    editing = r?.id ?? "new";
    type = r?.type ?? info?.types[0]?.id ?? "";
    url = r?.url ?? "";
    user = r?.user ?? "";
    password = error = "";
    found = null;
  }
  function pick(f: { url: string; type: string | null }) {
    url = f.url;
    if (f.type) type = f.type;
  }
  async function look() {
    looking = true;
    error = "";
    try {
      found = await networkFind();
      if (found.length === 1 && !url.trim()) pick(found[0]);
    } catch (err) {
      found = null;
      error = why(err, t("Ядро не відповіло."));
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
      info = await networkSet({ type, url: url.trim(), user: user.trim(), password: password || undefined, id: editing === "new" ? undefined : editing! });
      editing = null;
      toast(true, t("Роутер під'єднано. Розділ «Мережа» — у меню ліворуч."));
    } catch (err) {
      error = why(err, t("Ядро не відповіло."));
    } finally {
      password = "";
      busy = false;
    }
  }
  async function forget() {
    const r = ask!;
    ask = null;
    try {
      info = await networkSet({ forget: r.id });
      toast(true, t("Роутер «{name}» від'єднано.", { name: r.name }));
    } catch (err) {
      toast(false, why(err, t("Ядро не відповіло.")));
    }
  }
</script>

{#if info}
  <article class="card glass-2 rise form">
    <h3>{t("Мережа")}</h3>
    {#each info.routers as r (r.id)}
      <div class="field">
        <span class="selectable">{r.name}
          <span class="muted num">{[r.type_title, r.version].filter(Boolean).map((x) => "· " + x).join(" ")}</span>
          <span class="muted block">{[r.url, r.user].filter(Boolean).join(" · ")}</span></span>
        {#if !remote() && editing === null}
          <span class="picks"><Button kind="ghost" onclick={() => (ask = r)}>{t("Від'єднати")}</Button><Button onclick={() => edit(r)}>{t("Змінити…")}</Button></span>
        {/if}
      </div>
      {#if r.error}<p class="error">{r.error}</p>{/if}
      {#if r.plain}<p class="muted">{t("З'єднання з цим роутером не зашифроване: пароль видно в домашній мережі.")}</p>{/if}
    {/each}
    {#if editing === null}
      {#if remote() && !info.routers.length}
        <p class="muted">{t("Роутер не під'єднано. Адресу й пароль вводять у вікні Mozok на сервері.")}</p>
      {:else if !remote()}
        <div class="field">
          <span class="muted">{info.routers.length ? "" : t("З роутером Mozok бачить, хто де під'єднаний і чому пристрій відпадає від Wi-Fi.")}</span>
          <Button onclick={() => edit(null)}>{info.routers.length ? t("Додати ще один…") : t("Під'єднати роутер…")}</Button>
        </div>
      {/if}
    {:else}
      <form onsubmit={save}>
        {#if info.types.length > 1}
          <label class="field"><span>{t("Роутер")}</span>
            <select bind:value={type}>{#each info.types as x (x.id)}<option value={x.id}>{x.title}</option>{/each}</select></label>
        {:else}
          <div class="field"><span>{t("Роутер")}</span><span>{kind?.title}</span></div>
        {/if}
        <label class="field"><span>{t("Адреса")}</span>
          <input type="text" bind:value={url} autocomplete="off" spellcheck="false" placeholder="https://192.168.1.1" />
        </label>
        <div class="field">
          <span class="muted">{found === null ? t("Не знаєте адреси?") : found.length ? t("Знайдено в мережі:") : t("У мережі нічого не знайдено: введіть адресу вручну.")}</span>
          <span class="picks">
            {#each found ?? [] as f (f.url)}<Button onclick={() => pick(f)}>{f.url.replace(/^https?:\/\//, "")}{f.type ? "" : " · " + t("вид невідомий")}</Button>{/each}
            <Button busy={looking} onclick={look}>{t("Пошукати")}</Button>
          </span>
        </div>
        {#if kind?.fields.includes("user")}
          <label class="field"><span>{kind.labels?.user ?? t("Користувач")}</span><input type="text" bind:value={user} autocomplete="off" spellcheck="false" /></label>
        {/if}
        <label class="field"><span>{kind?.labels?.password ?? t("Пароль")}</span>
          <input type="password" bind:value={password} autocomplete="off" spellcheck="false" placeholder={editing === "new" ? "" : t("без змін")} />
        </label>
        {#if kind?.hint}<p class="muted">{kind.hint}</p>{/if}
        <p class="muted">{t("Пароль зберігається у сховищі облікових даних Windows; агенти його не бачать.")}</p>
        {#if error}<p class="error" role="alert">{error}</p>{/if}
        <div class="row">
          <Button disabled={busy} onclick={() => (editing = null)}>{t("Скасувати")}</Button>
          <Button kind="accent" {busy} disabled={!url.trim() || (editing === "new" && !password)}>{t("Перевірити й під'єднати")}</Button>
        </div>
      </form>
    {/if}
  </article>
{/if}

{#if askDef}<Dialog action={askDef} onconfirm={forget} oncancel={() => (ask = null)} />{/if}

<style>
  .card { border-radius: var(--r-m); }
  .form, form { display: grid; gap: var(--s3); }
  .form { padding: var(--s4); }
  h3 { font-size: var(--f-m); font-weight: 600; }
  .field { display: flex; align-items: center; justify-content: space-between; gap: var(--s4); min-height: 32px; flex-wrap: wrap; }
  .picks, .row { display: flex; gap: var(--s2); flex-wrap: wrap; align-items: center; }
  .row { justify-content: flex-end; }
  .block { display: block; }
  .error { color: var(--crit); }
  input {
    width: min(340px, 100%); min-height: 32px; padding: var(--s1) var(--s4); border: 0; border-radius: 999px;
    background: var(--hover); color: var(--text); box-shadow: inset 0 0 0 1px var(--line); font: inherit;
    user-select: text; -webkit-user-select: text;
  }
  input:focus { outline: none; box-shadow: inset 0 0 0 2px var(--accent); }
  input::placeholder { color: var(--faint); }
</style>
