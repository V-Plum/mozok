<script lang="ts">
  // Дошка доручень (AH-234): черга задач для агентів, хто що робить, питання до власника й підсумки. Поруч — доручення за розкладом.
  import { onMount } from "svelte";
  import { core, isWeb, why } from "$lib/core.svelte";
  import { locale, t } from "$lib/i18n.svelte";
  import type { ActionDef } from "$lib/types";
  import { boardGet, boardPost, type BoardInfo, type BoardTask } from "$lib/board/board";
  import TaskCard from "$lib/board/TaskCard.svelte";
  import Button from "$lib/ui/Button.svelte";
  import Dialog from "$lib/ui/Dialog.svelte";
  import Dot from "$lib/ui/Dot.svelte";

  let { toast, onchat }: { toast: (ok: boolean, text: string) => void; onchat: (id: string) => void } = $props();

  const POLL = 5000;
  const SHOWN = 10; // закритих задач видно одразу
  let info = $state<BoardInfo | null>(null);
  let busy = $state(false);
  let ask = $state<{ def: ActionDef; run: () => void } | null>(null);
  let editing = $state<number | "new" | null>(null);
  let form = $state({ name: "", body: "", link: "" });
  let all = $state(false);
  const canAct = $derived(!isWeb || core.web.level === "full");

  const of = (...states: BoardTask["state"][]) => (info?.items ?? []).filter((x) => states.includes(x.state));
  const closed = $derived(of("done", "failed", "cancelled").sort((a, b) => (b.closed ?? 0) - (a.closed ?? 0)));
  const groups = $derived([
    { id: "ask", title: t("Чекають на вас"), rows: [...of("waiting"), ...of("proposed")] },
    { id: "now", title: t("Роблять зараз"), rows: of("taken") },
    { id: "open", title: t("Черга"), rows: of("open") },
    { id: "closed", title: t("Закриті"), rows: all ? closed : closed.slice(0, SHOWN) },
  ].filter((g) => g.rows.length));

  let asked = 0; // відповідь на давніше опитування не перекриває стану після дії
  async function load() {
    const n = ++asked;
    try {
      const got = await boardGet();
      if (n === asked && !busy) info = got;
    } catch { /* ядро перезапускається: наступне опитування підхопить */ }
  }
  onMount(() => {
    load();
    const id = setInterval(load, POLL);
    return () => clearInterval(id);
  });

  async function act(body: Record<string, unknown>, done?: string): Promise<BoardInfo | null> {
    if (busy) return null;
    busy = true;
    asked++;
    try {
      info = await boardPost(body);
      if (done) toast(true, done);
      return info;
    } catch (e) {
      toast(false, why(e, t("Ядро не відповіло.")));
      return null;
    } finally {
      busy = false;
    }
  }
  function edit(task?: BoardTask) {
    form = { name: task?.name ?? "", body: task?.body ?? "", link: task?.link ?? "" };
    editing = task?.id ?? "new";
  }
  async function save() {
    if (await act({ save: { ...(editing === "new" ? {} : { id: editing }), ...form } }, t("Задачу збережено."))) editing = null;
  }
  function drop(task: BoardTask) {
    ask = { def: { id: "board.cancel", title: task.state === "proposed" ? t("Відхилити пропозицію") : t("Зняти задачу з дошки"), target: task.name, risk: "confirm", running: false,
                   summary: task.who ? t("Агента це не зупиняє: його розмова чи сесія працює далі. Задача перейде в закриті.") : t("Задача перейде в закриті, звідти її можна повернути.") } as ActionDef,
            run: () => { ask = null; act({ close: { id: task.id, state: "cancelled" } }); } };
  }
  function release(task: BoardTask) {
    ask = { def: { id: "board.release", title: t("Повернути задачу в чергу"), target: task.name, risk: "confirm", running: false,
                   summary: t("Попереднього агента це не зупиняє: якщо він ще працює, зупиніть його, перш ніж задачу візьме інший.") } as ActionDef,
            run: () => { ask = null; act({ release: task.id }, t("Задача знову в черзі.")); } };
  }
  const stamp = (ts: number) => new Date(ts * 1000).toLocaleString(locale(), { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
</script>

<div class="wrap">
  <article class="card glass-2 rise">
    <header>
      <div>
        <h3>{t("Дошка доручень")}</h3>
        <p class="muted">{t("Задачі для агентів: одна черга для розмов Mozok і для інших сесій, під'єднаних через MCP. Агент бере задачу, питає вас, коли треба, і звітує тут. Пропозиції агентів чекають на вашу згоду.")}</p>
      </div>
      {#if canAct && editing === null}<Button kind="accent" disabled={info === null} onclick={() => edit()}>{t("Нова задача")}</Button>{/if}
    </header>
    {#if editing !== null && info}
      <div class="form">
        <label><span class="muted">{t("Назва")}</span><input bind:value={form.name} maxlength={info.max_name} /></label>
        <label><span class="muted">{t("Що зробити")}</span><textarea bind:value={form.body} rows="4" maxlength={info.max_body}></textarea></label>
        <label><span class="muted">{t("Посилання або ключ задачі")}</span><input bind:value={form.link} maxlength="300" spellcheck="false" placeholder="AH-234" /></label>
        <div class="row">
          <Button kind="accent" {busy} disabled={busy || !form.name.trim()} onclick={save}>{t("Зберегти")}</Button>
          <Button kind="ghost" onclick={() => (editing = null)}>{t("Скасувати")}</Button>
        </div>
      </div>
    {/if}
  </article>

  {#if info === null}
    <p class="muted empty">{core.online ? t("Завантажую…") : t("Ядро не відповідає")}</p>
  {:else}
    {#if !groups.length && editing === null}<p class="muted empty">{t("Дошка порожня. Запишіть задачу й дайте її агентові або попросіть агента взяти її з черги.")}</p>{/if}
    {#each groups as g (g.id)}
      <h4 class="rise">{g.title} <span class="muted num">{g.id === "closed" ? closed.length : g.rows.length}</span></h4>
      {#each g.rows as task (task.id)}
        <TaskCard {task} {canAct} {busy} maxSaid={info.max_said} {act} {onchat} onedit={edit} ondrop={drop} onrelease={release} />
      {/each}
      {#if g.id === "closed" && closed.length > SHOWN}<div><Button kind="ghost" onclick={() => (all = !all)}>{all ? t("Згорнути") : t("Показати всі")}</Button></div>{/if}
    {/each}
    {#if info.runs.length}
      <h4 class="rise">{t("За розкладом, остання доба")} <span class="muted num">{info.runs.length}</span></h4>
      <article class="card glass-2 rise">
        <ul>
          {#each info.runs as r (r.id)}
            <li>
              <Dot state={r.running ? "ok" : r.ok === false ? "warn" : "unknown"} size="s" />
              <div class="it">
                <span>{r.name}</span>
                <span class="muted meta num">{r.running ? t("працює зараз") : `${r.at ? stamp(r.at) : ""} · ${r.ok === true ? t("розмову відкрито") : r.ok === false ? t("не запустилось") : t("пропущено")}`}{!r.running && r.ok !== true && r.note ? ` (${r.note})` : ""}</span>
              </div>
              {#if r.chat}<Button onclick={() => onchat(r.chat ?? "")}>{t("Відкрити розмову")}</Button>{/if}
            </li>
          {/each}
        </ul>
      </article>
    {/if}
  {/if}
</div>

{#if ask}<Dialog action={ask.def} onconfirm={() => ask?.run()} oncancel={() => (ask = null)} />{/if}

<style>
  .wrap { display: grid; gap: var(--s3); max-width: 920px; }
  .card { border-radius: var(--r-m); padding: var(--s4); display: grid; gap: var(--s3); }
  header { display: flex; align-items: flex-start; justify-content: space-between; gap: var(--s4); flex-wrap: wrap; }
  header p { max-width: 640px; margin-top: 4px; }
  h3 { font-size: var(--f-m); font-weight: 600; }
  h4 { margin: var(--s2) 0 0; font-size: var(--f-s); font-weight: 600; }
  .form { display: grid; gap: var(--s3); max-width: 640px; }
  .form label { display: grid; gap: 4px; font-size: var(--f-xs); }
  textarea { resize: vertical; min-height: 80px; }
  input, textarea { background: var(--hover); border: 0; border-radius: var(--r-s); padding: 6px 10px; color: var(--text); font: inherit; box-shadow: inset 0 0 0 1px var(--line); }
  .row { display: flex; gap: var(--s2); flex-wrap: wrap; }
  .meta { font-size: var(--f-xs); }
  .empty { padding: var(--s5); text-align: center; }
  ul { list-style: none; margin: 0; padding: 0; }
  li { display: flex; align-items: center; gap: var(--s3); padding: var(--s2) 0; }
  li + li { box-shadow: inset 0 1px 0 var(--line); }
  .it { flex: 1; min-width: 0; display: grid; gap: 2px; overflow-wrap: anywhere; }
</style>
