<script lang="ts" module>
  type Form = { title: string; hook: string; description: string; body: string };
  const DRAFT = "cc.memdraft";        // незбережена правка переживає перехід на іншу сторінку й перезавантаження
</script>

<script lang="ts">
  // Пам'ять агента (AH-231): що Claude Code запам'ятав про дім і вподобання — знайти, виправити, видалити.
  import { onMount } from "svelte";
  import { ApiError, core, isWeb, memoryGet, memoryPost, memoryRead, why } from "$lib/core.svelte";
  import { locale, t } from "$lib/i18n.svelte";
  import type { MemoryInfo, MemoryItem, MemoryRecord } from "$lib/agents/memory";
  import Button from "$lib/ui/Button.svelte";

  let { toast }: { toast: (ok: boolean, text: string) => void } = $props();

  let info = $state<MemoryInfo | null>(null);
  let trouble = $state("");
  let q = $state("");
  let open = $state<MemoryRecord | null>(null);
  let editing = $state(false);
  let form = $state<Form>({ title: "", hook: "", description: "", body: "" });
  let theirs = $state<MemoryRecord | null>(null);      // поки власник правив, агент записав своє: вибирає людина
  let busy = $state("");
  const canAct = $derived(!isWeb || core.web.level === "full");
  const TYPE: Record<string, () => string> = { user: () => t("про вас"), feedback: () => t("ваше побажання"), project: () => t("проєкт"), reference: () => t("довідка") };

  const FIELDS = [["title", () => t("Назва")], ["hook", () => t("Рядок у переліку")], ["description", () => t("Опис")]] as const;

  const norm = (s: string) => s.toLowerCase().replace(/[’ʼ`‘]/g, "'");
  const words = $derived(norm(q).split(/\s+/).filter(Boolean));
  const shown = $derived((info?.items ?? []).filter((x) => {
    const all = norm([x.title, x.description, x.file, x.text].join(" "));
    return words.every((w) => all.includes(w));
  }));
  const dirty = $derived(editing && !!open && (form.title !== open.title || form.hook !== open.hook || form.description !== open.description || form.body.trim() !== open.body.trim()));
  const stamp = (ts: number) => new Date(ts * 1000).toLocaleDateString(locale(), { day: "numeric", month: "short", year: new Date(ts * 1000).getFullYear() === new Date().getFullYear() ? undefined : "numeric" });

  let gen = 0;
  async function load(place = info?.place ?? kept?.place ?? undefined) {
    const mine = ++gen;
    try { const r = await memoryGet(place); if (mine === gen) { info = r; trouble = ""; } }
    catch (e) { if (mine === gen) trouble = why(e, t("Ядро не відповіло.")); }
  }
  // Чернетку прибирають лише збереження, «Скасувати» або «Прибрати»: невдале завантаження її не стирає.
  let kept = $state.raw<{ place: string; open: MemoryRecord; form: Form } | null>(null);
  const orphan = $derived(!!kept && !!info && (info.place !== kept.place || !info.items.some((x) => x.file === kept?.open.file)));
  onMount(() => {
    try { kept = JSON.parse(sessionStorage.getItem(DRAFT) ?? "null"); } catch {}
    load(kept?.place);
  });
  $effect(() => {                       // перше ж вдале завантаження повертає правку на місце; запису вже немає — показуємо сам текст
    if (kept && info && !orphan && !open) { open = kept.open; form = kept.form; editing = true; kept = null; }
  });
  function forget() {
    kept = null;
    try { sessionStorage.removeItem(DRAFT); } catch {}
  }
  $effect(() => {
    if (editing && open && !dirty && !kept) { try { sessionStorage.removeItem(DRAFT); } catch {} }      // повернув усе, як було
    if (!dirty || !open) return;
    try { sessionStorage.setItem(DRAFT, JSON.stringify({ place: info?.place, open, form })); } catch {}
  });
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
    editing = true; theirs = null;
  }
  async function act(body: Record<string, unknown>, done: string): Promise<boolean> {
    busy = "act";
    try {
      info = await memoryPost({ place: info?.place, ...body });
      toast(true, done);
      return true;
    } catch (e) {
      toast(false, why(e, t("Ядро не відповіло.")));
      // Агент устиг змінити запис: показуємо його версію поруч із набраним, а не підміняємо одне одним мовчки.
      if (e instanceof ApiError && e.status === 409 && open) {
        const now = await memoryRead(info?.place ?? "", open.file).catch(() => null);
        if (editing) theirs = now;
        else if (now) open = now;
      }
      return false;
    } finally {
      busy = "";
    }
  }
  /** mine — записати набране поверх нової версії агента; поля, яких власник не чіпав, лишаються агентові. */
  function resolve(mine: boolean) {
    if (!theirs || !open) return;
    const was: Form = { title: open.title, hook: open.hook, description: open.description, body: open.body.trim() }, now: Form = { title: theirs.title, hook: theirs.hook, description: theirs.description, body: theirs.body.trim() };
    if (mine) for (const k of ["title", "hook", "description", "body"] as const) if (form[k] === was[k]) form[k] = now[k];
    if (!mine) { editing = false; forget(); }
    open = theirs; theirs = null;
    if (mine) save();
  }
  async function save() {
    if (!open || theirs) return;
    const file = open.file, was = open;
    const own = Object.fromEntries((["title", "hook", "description"] as const).filter((k) => form[k] !== was[k]).map((k) => [k, form[k]]));      // лише те, що справді змінили
    if (await act({ file, sha: open.sha, body: form.body, ...own }, t("Запис виправлено."))) {
      editing = false; forget();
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
    {#if info?.claude === false && !info.items.length}<p class="muted">{t("Записи, які можна переглянути й виправити, веде лише Claude Code, а його на цьому комп'ютері немає.")}</p>{:else}
    <p class="muted">{t("Що Claude Code сам записав про дім і ваші вподобання. На початку кожної розмови він читає перелік назв, а потрібний запис — коли до нього дійде справа. Тут можна виправити неточне й прибрати зайве.")}</p>{/if}
    {#if info?.claude !== false || info.items.length || info.places.length > 1}
      <div class="row">
        <input type="search" bind:value={q} placeholder={t("Знайти в пам'яті")} aria-label={t("Знайти в пам'яті")} spellcheck="false" />
        {#if (info?.places.length ?? 0) > 1}
          <select aria-label={t("Робоча тека")} value={info?.place} disabled={dirty} onchange={(e) => { open = null; editing = false; load(e.currentTarget.value); }}>
            {#each info?.places ?? [] as p (p.id)}<option value={p.id}>{p.cwd} · {p.count}</option>{/each}
          </select>
        {/if}
        {#if info?.items.length}<span class="muted num">{q.trim() ? t("{n} із {all}", { n: shown.length, all: info.items.length }) : t("записів: {n}", { n: info.items.length })}</span>{/if}
      </div>
    {/if}
    {#if info?.moved}<p class="warn">{t("У налаштуваннях Claude Code пам'ять перенесено в іншу теку (autoMemoryDirectory). Нових записів звідти Mozok не показує.")}</p>{/if}
    {#if info?.long}<p class="warn">{t("Перелік задовгий: на початку розмови агент читає лише перші 200 рядків або 25 КБ. Скоротіть рядки або видаліть зайві записи.")}</p>{/if}
    {#if info?.skipped}<p class="muted">{t("Файлів у підтеках, яких тут не видно: {n}", { n: info.skipped })}</p>{/if}
    {#if dirty}<p class="muted">{t("Є незбережена правка: інші записи відкриються, коли ви її збережете чи скасуєте.")}</p>{/if}
  </article>

  {#if kept && orphan}
    <article class="card glass-2 rise" role="status">
      <h3>{t("Незбережена правка")}</h3>
      <p class="muted">{t("Запису «{title}» у пам'яті вже немає: агент його прибрав або перейменував. Ось ваш текст, щоб його не втратити.", { title: kept.form.title })}</p>
      <div class="text selectable">{[kept.form.hook, kept.form.description, kept.form.body].filter(Boolean).join("\n\n")}</div>
      <div class="row"><Button kind="ghost" onclick={forget}>{t("Прибрати")}</Button></div>
    </article>
  {/if}

  {#if !info}
    <p class="muted empty">{trouble || t("Завантажую…")}</p>
  {:else if !info.items.length && info.claude === false}
    <!-- агента, який веде записи, немає: сказано вище -->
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
            <span class="muted meta num">{[x.listed ? "" : t("не в переліку"), TYPE[x.type]?.(), stamp(x.changed)].filter(Boolean).join(" · ")}</span>
            {#if x.description && !on}<span class="muted about">{x.description}</span>{/if}
          </button>
          {#if on && open}
            {#if editing}
              <div class="form">
                {#if theirs}
                  <div class="clash" role="alert">
                    <b>{t("Поки ви правили, агент змінив цей запис. Його версія:")}</b>
                    {#each FIELDS as [key, label] (key)}
                      {#if theirs[key].trim() !== open[key].trim()}<p class="selectable"><span class="muted">{label()}:</span> {theirs[key].trim() || "—"}</p>{/if}
                    {/each}
                    {#if FIELDS.every(([k]) => theirs?.[k].trim() === open?.[k].trim()) && theirs.body.trim() === open.body.trim()}<p class="muted">{t("Назва, рядок, опис і текст ті самі: змінились лише службові поля.")}</p>{/if}
                    {#if theirs.body.trim() !== open.body.trim()}<div class="text selectable">{theirs.body.trim()}</div>{/if}
                    <div class="row">
                      <Button kind="accent" disabled={!!busy} onclick={() => resolve(true)}>{t("Записати мій варіант")}</Button>
                      <Button kind="ghost" disabled={!!busy} onclick={() => resolve(false)}>{t("Лишити версію агента")}</Button>
                    </div>
                  </div>
                {/if}
                <label><span class="muted">{t("Назва")}</span><input bind:value={form.title} maxlength="200" /></label>
                <label><span class="muted">{t("Рядок у переліку: його агент читає на початку кожної розмови")}</span><textarea bind:value={form.hook} rows="2" maxlength="1000"></textarea></label>
                {#if open.described}<label><span class="muted">{t("Опис: за ним агент вирішує, чи відкривати запис")}</span><textarea bind:value={form.description} rows="2" maxlength="2000"></textarea></label>{/if}
                <label><span class="muted">{t("Текст")}</span><textarea class="body" bind:value={form.body} rows="12" spellcheck="false"></textarea></label>
                <div class="row">
                  <Button kind="accent" busy={busy === "act"} disabled={!dirty || !form.body.trim() || !!busy || !!theirs} onclick={save}>{t("Зберегти")}</Button>
                  <Button kind="ghost" onclick={() => { editing = false; forget(); if (theirs) { open = theirs; theirs = null; } }}>{t("Скасувати")}</Button>
                </div>
              </div>
            {:else}
              {#if open.description}<p class="muted desc selectable">{open.description}</p>{/if}
              <div class="text selectable">{open.body.trim()}</div>
              <div class="row">
                {#if canAct}
                  <Button disabled={!!busy || !!kept} onclick={edit}>{t("Змінити")}</Button>
                  {#if open.previous}<Button kind="ghost" disabled={!!busy || !!kept} onclick={() => { const old = open?.previous; edit(); if (old) form = { title: old.title ?? form.title, hook: old.hook ?? form.hook, description: old.description, body: old.body.trim() }; }}>{t("Попередня версія")}</Button>{/if}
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

  {#if info?.codex}
    <article class="card glass-2 rise">
      <h3>{t("Пам'ять Codex")}</h3>
      <p class="muted">{info.codex.on && info.codex.part === "old" ? t("Нового Codex не записує, але вже складені зведення минулих розмов читає.")
        : info.codex.on && info.codex.part === "unused" ? t("Codex складає зведення з минулих розмов, але не користується ними.")
        : info.codex.on ? t("Увімкнена. Codex сам складає зведення з минулих розмов і сам його переписує, тож виправити запис звідси не можна: правка не втрималась би.")
        : info.codex.on === false ? t("Вимкнена: між розмовами Codex нічого не запам'ятовує. Вмикають її в самому Codex.") : t("Codex не сказав, чи веде він пам'ять.")}
        {t("Сталі побажання для Codex записують у файл AGENTS.md робочої теки: його він читає на початку кожної розмови.")}</p>
      {#if info.codex.on && info.codex.folder}<p class="muted path selectable">{info.codex.folder}</p>{/if}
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
  .warn { color: var(--warn); }
  .clash { display: grid; gap: var(--s2); padding: var(--s3); border-radius: var(--r-s); box-shadow: inset 0 0 0 1px var(--warn); min-width: 0; }
  .clash p { overflow-wrap: anywhere; }
  .clash .text { max-height: 40vh; overflow-y: auto; margin: 0; }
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
