<script lang="ts">
  // Налаштування → Плагіни (AH-159): перевірки, дії й завдання, написані для конкретного дому.
  import { onMount } from "svelte";
  import { ApiError, core, remote, shutdownCore, why } from "$lib/core.svelte";
  import { t } from "$lib/i18n.svelte";
  import { pluginAdd, plugins, pluginSet, pluginSettings, pluginsReset, pluginTrust, words, type PluginOffer, type PluginRow, type PluginsInfo, type SettingValue } from "$lib/plugins";
  import Button from "$lib/ui/Button.svelte";
  import Dot from "$lib/ui/Dot.svelte";
  import PluginCatalog from "./PluginCatalog.svelte";
  import PluginForm from "./PluginForm.svelte";

  let { toast }: { toast: (ok: boolean, text: string) => void } = $props();

  let info = $state<PluginsInfo | null>(null);
  let busy = $state<string | null>(null);
  let ask = $state<PluginRow | null>(null); // код плагіна вмикається лише після попередження
  let askTrust = $state<PluginRow | null>(null); // «довіряти змінам» — теж
  let restarting = $state(false);
  let open = $state<string | null>(null); // чиї налаштування розгорнуто
  const restart = $derived(!!info?.plugins.some((p) => p.restart));

  const load = async () => (info = await plugins().catch(() => null));
  onMount(load);
  // Ядро перезапустилось — перелік уже інший.
  let was = true;
  $effect(() => {
    const on = core.online;
    if (on && !was) { restarting = false; load(); }
    was = on;
  });

  async function run(id: string, act: () => Promise<PluginsInfo>): Promise<boolean> {
    ask = askTrust = null;
    busy = id;
    try {
      info = await act();
      return true;
    } catch (e) {
      toast(false, why(e, t("Ядро не відповіло.")));
      return false;
    } finally {
      busy = null;
    }
  }
  const set = (p: PluginRow, on: boolean) => run(p.id, () => pluginSet(p.id, on));
  const trust = (p: PluginRow, on: boolean) => run(p.id, () => pluginTrust(p.id, on));
  const reset = () => run("*", pluginsReset);
  async function add(o: PluginOffer) {
    if ((await run(o.id, () => pluginAdd(o.id))) && info?.plugins.find((p) => p.id === o.id)?.settings?.length) open = o.id;
  }
  async function save(p: PluginRow, v: Record<string, SettingValue>) {
    if (await run(p.id, () => pluginSettings(p.id, v))) {
      open = null;
      toast(true, t("Збережено"));
    }
  }
  async function apply() {
    restarting = true;
    try {
      await shutdownCore(false);
    } catch (e) {
      if (!(e instanceof ApiError)) return; // зв'язок обірвав сам перезапуск
      restarting = false;
      toast(false, why(e, t("Ядро не відповіло.")));
    }
  }
  function parts(p: PluginRow): string {
    const xs: [number | undefined, (n: number) => string][] = [
      [p.checks, (n) => t("перевірок: {n}", { n })], [p.actions, (n) => t("дій: {n}", { n })],
      [p.jobs, (n) => t("завдань: {n}", { n })], [p.engines, (n) => t("двигунів: {n}", { n })],
    ];
    return xs.filter(([n]) => n).map(([n, f]) => f(n!)).join(" · ");
  }
</script>

{#if info}
  <article class="card glass-2 rise form">
    <h3>{t("Плагіни")}</h3>
    <p class="muted">{t("Додають перевірки, дії й завдання для вашого дому. Плагін — тека з описом; кладуть її сюди:")} <code class="selectable">{info.folder}</code></p>
    {#if info.unsigned}
      {#if !info.stray}<p class="error">{info.unreadable
        ? t("Перелік увімкнених плагінів не читається, тому жоден плагін не завантажено. Увімкніть потрібні заново; старий файл лишиться поруч копією.")
        : t("Перелік увімкнених плагінів змінено не через Mozok (або Mozok встановлено заново в ту саму теку), тому жоден плагін не завантажено. Увімкніть потрібні заново.")}</p>{/if}
      {#if !remote()}<div class="row"><Button {...{ busy: busy === "*" }} disabled={busy !== null} onclick={reset}>{t("Зрозуміло, почати перелік заново")}</Button></div>{/if}
    {/if}
    {#if info.stray}<p class="error">{t("Перелік увімкнених плагінів змінено не через Mozok, і з'ясувалось це вже після старту: плагіни з нього ще працюють. Перезапустіть Mozok, тоді ввімкніть потрібні заново.")}</p>{/if}
    {#if info.ignored?.length}<p class="error">{t("Рядок plugins.trusted у config.yaml більше не діє, його прибрано. За ним не завантажено: {list}. Якщо плагін потрібен, увімкніть його тут.", { list: info.ignored.join(", ") })}</p>{/if}
    {#each info.plugins as p (p.id)}
      <div class="plugin">
        <div class="field">
          <span class="name"><Dot state={p.error ? "warn" : p.enabled && !p.restart ? "ok" : "unknown"} size="s" />
            {words(p, p.name)} <span class="muted num">{p.version}</span></span>
          {#if !remote()}
            {#if p.settings?.length}<Button kind="ghost" expanded={open === p.id} label={t("Налаштування плагіна «{name}»", { name: words(p, p.name) })} disabled={busy !== null} onclick={() => (open = open === p.id ? null : p.id)}>{t("Налаштувати")}</Button>{/if}
            {#if p.enabled && p.has_code}<Button kind="ghost" disabled={busy !== null} onclick={() => (p.trusted ? trust(p, false) : (askTrust = p))}>{p.trusted ? t("Знову підтверджувати зміни") : t("Довіряти змінам…")}</Button>{/if}
            {#if p.enabled && p.changed}<Button kind="accent" busy={busy === p.id} disabled={busy !== null} onclick={() => (ask = p)}>{t("Підтвердити зміни…")}</Button>{/if}
            {#if p.enabled}<Button busy={busy === p.id} disabled={busy !== null} onclick={() => set(p, false)}>{t("Вимкнути")}</Button>
            {:else}<Button busy={busy === p.id} disabled={busy !== null || !!p.error || !!p.missing?.length} onclick={() => (p.has_code ? (ask = p) : set(p, true))}>{t("Увімкнути")}</Button>{/if}
          {/if}
        </div>
        {#if p.summary}<p class="muted">{words(p, p.summary)}</p>{/if}
        {#if p.error}<p class="error">{p.error}</p>
        {:else if parts(p)}<p class="muted num">{parts(p)}</p>{/if}
        {#if p.trusted}<p class="muted">{t("Змінам файлів цього плагіна Mozok довіряє без перепитування.")}</p>{/if}
        {#if !p.enabled && !p.error && p.missing?.length}<p class="muted">{t("Щоб увімкнути, заповніть: {list}", { list: p.missing.map((x) => words(p, x)).join(", ") })}</p>{/if}
        {#if open === p.id && p.settings?.length && !remote()}<PluginForm plugin={p} busy={busy === p.id} disabled={busy !== null} onsave={(v) => save(p, v)} />{/if}
        {#if askTrust?.id === p.id}
          <div class="ask" role="alertdialog" aria-label={p.name}>
            <p>{t("Після цього Mozok запускатиме код плагіна, хай як зміняться його файли, і не перепитуватиме. Вмикайте лише для плагіна, який правите самі: будь-яка програма, що може писати в його теку, отримає права Mozok.")}</p>
            <div class="row"><Button onclick={() => (askTrust = null)}>{t("Скасувати")}</Button>
              <Button kind="danger" onclick={() => trust(p, true)}>{t("Довіряти змінам")}</Button></div>
          </div>
        {/if}
        {#if ask?.id === p.id}
          <div class="ask" role="alertdialog" aria-label={p.name}>
            <p>{t("У плагіні є програмний код. Він працюватиме з правами Mozok: бачитиме Home Assistant, файли й мережу. Вмикайте лише те, чому довіряєте.")}</p>
            <div class="row"><Button onclick={() => (ask = null)}>{t("Скасувати")}</Button>
              <Button kind="danger" onclick={() => set(p, true)}>{t("Довіряю, увімкнути")}</Button></div>
          </div>
        {/if}
      </div>
    {:else}
      <p class="muted">{t("Плагінів поки немає.")}</p>
    {/each}
    {#if info.sealed === false && !info.unsigned && info.plugins.some((p) => p.enabled)}<p class="muted">{t("Печатки на переліку ввімкнених плагінів немає: сховище паролів Windows недоступне.")}</p>{/if}
    {#if restart && !remote()}
      <div class="field"><span>{t("Зміни діятимуть після перезапуску ядра (кілька секунд, агенти теж перезапустяться).")}</span>
        <Button kind="accent" busy={restarting} onclick={apply}>{t("Перезапустити ядро")}</Button></div>
    {/if}
    {#if info.offers?.length && !remote() && !info.unsigned}<PluginCatalog offers={info.offers} {busy} onadd={add} />{/if}
  </article>
{/if}

<style>
  .card { border-radius: var(--r-m); }
  .form { display: grid; gap: var(--s3); padding: var(--s4); }
  h3 { font-size: var(--f-m); font-weight: 600; }
  .plugin { display: grid; gap: var(--s1); }
  .field, .row { display: flex; align-items: center; justify-content: space-between; gap: var(--s2); min-height: 32px; flex-wrap: wrap; }
  .name { display: inline-flex; align-items: center; gap: var(--s2); margin-right: auto; }
  .row { justify-content: flex-end; }
  .ask { display: grid; gap: var(--s2); padding: var(--s3); border-radius: var(--r-s); background: var(--hover); }
  .error { color: var(--warn); }
</style>
