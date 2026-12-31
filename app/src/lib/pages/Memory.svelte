<script lang="ts">
  // Пам'ять агента (AH-231): що Claude Code запам'ятав про дім і вподобання — знайти, виправити, видалити.
  import { onMount } from "svelte";
  import { ApiError, core, isWeb, memoryGet, memoryPost, memoryRead, why } from "$lib/core.svelte";
  import { locale, t } from "$lib/i18n.svelte";
  import type { MemoryInfo, MemoryItem, MemoryRecord } from "$lib/types";
  import Button from "$lib/ui/Button.svelte";

  let { toast }: { toast: (ok: boolean, text: string) => void } = $props();

  let info = $state<MemoryInfo | null>(null);
  let trouble = $state("");
  let q = $state("");
  let open = $state<MemoryRecord | null>(null);
  let editing = $state(false);
  let form = $state({ title: "", hook: "", description: "", body: "" });
  let busy = $state("");
  const canAct = $derived(!isWeb || core.web.level === "full");
  const TYPE: Record<string, () => string> = { user: () => t("про вас"), feedback: () => t("ваше побажання"), project: () => t("проєкт"), reference: () => t("довідка") };

  const norm = (s: string) => s.toLowerCase().replace(/[’ʼ`‘]/g, "'");
  const words = $derived(norm(q).split(/\s+/).filter(Boolean));
  const shown = $derived((info?.items ?? []).filter((x) => {
    const all = norm([x.title, x.description, x.file, x.text].join(" "));
    return words.every((w) => all.includes(w));
  }));
  const dirty = $derived(editing && !!open && (form.title !== open.title || form.hook !== open.hook || form.description !== open.description || form.body.trim() !== open.body.trim()));
  const stamp = (ts: number) => new Date(ts * 1000).toLocaleDateString(locale(), { day: "numeric", month: "short", year: new Date(ts * 1000).getFullYear() === new Date().getFullYear() ? undefined : "numeric" });

  async function load(place = info?.place ?? undefined) {
    try { info = await memoryGet(place); trouble = ""; }
    catch (e) { trouble = why(e, t("Ядро не відповіло.")); }
  }
  onMount(() => { load(); });
  async function show(x: MemoryItem) {
    if (dirty || busy) return;
    if (open?.file === x.file) { open = null; editing = false; return; }
    busy = x.file;
    try { open = await memoryRead(info?.place ?? "", x.file); editing = false; }
    catch (e) { toast(false, why(e, t("Ядро не відповіло."))); load(); }
    finally { busy = ""; }
  }
  function edit() {
    if (!open) return;
    form = { title: open.title, hook: open.hook, description: open.description, body: open.body.trim() };
    editing = true;
  }
  async function act(body: Record<string, unknown>, done: string): Promise<boolean> {
    busy = "act";
    try {
      info = await memoryPost({ place: info?.place, ...body });
      toast(true, done);
      return true;
    } catch (e) {
      toast(false, why(e, t("Ядро не відповіло.")));
      // Агент устиг змінити запис: нова версія стає на місце старої, а набране лишається у формі.
      if (e instanceof ApiError && e.status === 409 && open) {
        const mine = editing ? $state.snapshot(form) : null;
        open = await memoryRead(info?.place ?? "", open.file).catch(() => open);
        if (mine) form = mine;
      }
      return false;
    } finally {
      busy = "";
    }
  }
  async function save() {
    if (!open) return;
    const row = form.title !== open.title || form.hook !== open.hook;      // перелік чіпаємо, лише коли його рядок справді змінили
    const file = open.file;
    if (await act({ file, sha: open.sha, body: form.body, description: form.description, ...(row ? { title: form.title, hook: form.hook } : {}) }, t("Запис виправлено."))) {
      editing = false;
      open = await memoryRead(info?.place ?? "", file).catch(() => null);
    }
  }
  async function remove() {
    if (open && await act({ file: open.file, sha: open.sha, delete: true }, t("Запис видалено. Його можна повернути внизу сторінки."))) { open = null; editing = false; }
  }
</script>

<svelte:window onfocus={() => { if (!editing && !busy) load(); }} />

<div class="wrap">
  <article class="card glass-2 rise">
    <h3>{t("Пам'ять агента")}</h3>
    <p class="muted">{t("Що Claude Code сам записав про дім і ваші вподобання. На початку кожної розмови він читає перелік назв, а потрібний запис — коли до нього дійде справа. Тут можна виправити неточне й прибрати зайве.")}</p>
    <div class="row">
      <input type="search" bind:value={q} placeholder={t("Знайти в пам'яті")} aria-label={t("Знайти в пам'яті")} spellcheck="false" />
      {#if (info?.places.length ?? 0) > 1}
        <select aria-label={t("Робоча тека")} value={info?.place} disabled={editing} onchange={(e) => { open = null; load(e.currentTarget.value); }}>
          {#each info?.places ?? [] as p (p.id)}<option value={p.id}>{p.cwd} · {p.count}</option>{/each}
        </select>
      {/if}
      {#if info?.items.length}<span class="muted num">{q.trim() ? t("{n} із {all}", { n: shown.length, all: info.items.length }) : t("записів: {n}", { n: info.items.length })}</span>{/if}
    </div>
  </article>

  {#if !info}
    <p class="muted empty">{trouble || t("Завантажую…")}</p>
  {:else if !info.items.length}
    <p class="muted empty">{t("Агент ще нічого не запам'ятав. Записи з'являються самі під час розмов, а ще можна попросити: «запам'ятай, що…».")}</p>
  {:else if !shown.length}
    <p class="muted empty">{t("Нічого не знайдено.")}</p>
  {:else}
    <ul class="card glass-2 rise list">
      {#each shown as x (x.file)}
        {const on = $derived(open?.file === x.file)}
        <li class={{ on }}>
          <button class="head" aria-expanded={on} disabled={dirty && !on} onclick={() => show(x)}>
            <b>{x.title}</b>
            <span class="muted meta num">{[TYPE[x.type]?.(), stamp(x.changed)].filter(Boolean).join(" · ")}</span>
            {#if x.description && !on}<span class="muted about">{x.description}</span>{/if}
          </button>
          {#if on && open}
            {#if editing}
              <div class="form">
                <label><span class="muted">{t("Назва")}</span><input bind:value={form.title} maxlength="200" /></label>
                <label><span class="muted">{t("Рядок у переліку: його агент читає на початку кожної розмови")}</span><textarea bind:value={form.hook} rows="2" maxlength="1000"></textarea></label>
                {#if open.described}<label><span class="muted">{t("Опис: за ним агент вирішує, чи відкривати запис")}</span><textarea bind:value={form.description} rows="2" maxlength="2000"></textarea></label>{/if}
                <label><span class="muted">{t("Текст")}</span><textarea class="body" bind:value={form.body} rows="12" spellcheck="false"></textarea></label>
                <div class="row">
                  <Button kind="accent" busy={busy === "act"} disabled={!dirty || !form.body.trim() || !!busy} onclick={save}>{t("Зберегти")}</Button>
                  <Button kind="ghost" onclick={() => (editing = false)}>{t("Скасувати")}</Button>
                </div>
              </div>
            {:else}
              {#if open.description}<p class="muted desc selectable">{open.description}</p>{/if}
              <div class="text selectable">{open.body.trim()}</div>
              <div class="row">
                {#if canAct}
                  <Button disabled={!!busy} onclick={edit}>{t("Змінити")}</Button>
                  <Button kind="ghost" busy={busy === "act"} disabled={!!busy} onclick={remove}>{t("Видалити")}</Button>
                {/if}
                <span class="muted path selectable">{open.path}</span>
              </div>
            {/if}
          {/if}
        </li>
      {/each}
    </ul>
  {/if}

  {#if info?.removed.length && canAct}
    <article class="card glass-2 rise">
      <h3>{t("Видалене")}</h3>
      <p class="muted">{t("Зберігається 30 днів.")}</p>
      {#each info.removed as x (x.id)}
        <div class="row gone"><span>{x.title}</span><span class="muted num">{stamp(x.at)}</span>
          <Button kind="ghost" disabled={!!busy} onclick={() => act({ restore: x.id }, t("Запис повернуто."))}>{t("Повернути")}</Button></div>
      {/each}
    </article>
  {/if}
</div>

<style>
  .wrap { display: grid; gap: var(--s4); max-width: 920px; }
  .card { border-radius: var(--r-m); padding: var(--s4); display: grid; gap: var(--s3); min-width: 0; }
  h3 { font-size: var(--f-m); font-weight: 600; }
  .card > p { max-width: 640px; }
  .row { display: flex; gap: var(--s2); flex-wrap: wrap; align-items: center; }
  input[type="search"] { flex: 1 1 220px; min-width: 0; }
  select { max-width: 100%; min-width: 0; }
  .list { list-style: none; margin: 0; padding: var(--s2); gap: 0; }
  li { min-width: 0; padding: 0 var(--s3); }
  li.on { border-radius: var(--r-s); background: var(--hover); padding-bottom: var(--s3); }
  li:not(.on):hover { background: var(--hover); }
  li + li:not(.on) { border-top: 1px solid var(--line); }
  .head { display: grid; grid-template-columns: 1fr auto; gap: 2px var(--s3); width: 100%; padding: var(--s3) 0; border: 0; background: none; color: inherit; text-align: left; align-items: baseline; }
  .head:disabled { opacity: 0.5; }
  .head b { font-weight: 600; overflow-wrap: anywhere; }
  .meta { font-size: var(--f-xs); white-space: nowrap; }
  .about { grid-column: 1 / -1; font-size: var(--f-s); overflow-wrap: anywhere; display: -webkit-box; -webkit-line-clamp: 2; line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
  .desc { margin-bottom: var(--s3); overflow-wrap: anywhere; }
  .text { white-space: pre-wrap; overflow-wrap: anywhere; margin-bottom: var(--s3); }
  .path { font-size: var(--f-xs); overflow-wrap: anywhere; min-width: 0; }
  .form { display: grid; gap: var(--s3); }
  .form label { display: grid; gap: 4px; font-size: var(--f-xs); min-width: 0; }
  input, textarea, select {
    padding: var(--s2) var(--s3); border: 0; border-radius: var(--r-s); background: var(--hover); color: var(--text);
    box-shadow: inset 0 0 0 1px var(--line); font: inherit; font-size: var(--f-s); user-select: text; -webkit-user-select: text;
  }
  textarea { resize: vertical; }
  .body { min-height: 180px; }
  .gone span:first-child { flex: 1 1 auto; min-width: 0; overflow-wrap: anywhere; }
  .empty { padding: var(--s5); text-align: center; }
  @media (max-width: 760px) { .head { min-height: 44px; } input, textarea, select { font-size: 16px; } input, select { min-height: 44px; } }   /* менший шрифт Safari наближає сам */
</style>
