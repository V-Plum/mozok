<script lang="ts">
  // Одна задача дошки: хто робить, що каже, і дії власника, можливі в цьому стані.
  import { locale, t } from "$lib/i18n.svelte";
  import type { BoardTask } from "$lib/board/board";
  import { chats } from "$lib/core.svelte";
  import { MODEL } from "$lib/chat/names";
  import Button from "$lib/ui/Button.svelte";
  import Dot from "$lib/ui/Dot.svelte";

  let { task, canAct, busy, maxSaid, act, onchat, onedit, ondrop, onrelease }: {
    task: BoardTask; canAct: boolean; busy: boolean; maxSaid: number;
    act: (body: Record<string, unknown>, done?: string) => Promise<{ opened?: string } | null>;
    onchat: (id: string) => void; onedit: (task: BoardTask) => void; ondrop: (task: BoardTask) => void; onrelease: (task: BoardTask) => void;
  } = $props();

  // Моделі — того агента, який відповідає типово (AH-345): на комп'ютері може бути лише Codex.
  let models = $state<[string, string][]>([]);
  async function offer() {
    giving = true;
    const v = await chats().catch(() => null);
    models = !v ? [] : v.choice?.now === "codex" ? (v.codex?.models ?? []).map((m) => [m.id, m.title]) : v.models.map((m) => [m, MODEL[m] ?? m]);
    if (!models.some(([id]) => id === model)) model = "";
  }
  const SILENT = 6 * 3600; // сесія ззовні мовчить довше — варто глянути, чи вона ще робить
  let reply = $state("");
  let asked: number | null = null; // питання, на яке почали писати відповідь: змінилось — ядро відмовить, а не прийме «так» на інше
  let giving = $state(false);
  let model = $state("");
  let minutes = $state<number | null>(null);

  const held = $derived(task.state === "taken" || task.state === "waiting");
  const closed = $derived(task.state === "done" || task.state === "failed" || task.state === "cancelled");
  const silent = $derived(held && !task.live && Date.now() / 1000 - (task.seen ?? task.taken ?? 0) > SILENT);
  const badMinutes = $derived(minutes !== null && (!Number.isInteger(minutes) || minutes < 0 || minutes > 240));
  const dot = $derived(task.state === "waiting" || task.state === "failed" || (held && (task.live === "asks" || task.live === "gone" || task.live === "idle")) || silent ? "warn" as const
    : task.state === "taken" || task.state === "done" ? "ok" as const : "unknown" as const);
  const stamp = (ts: number | null) => (ts ? new Date(ts * 1000).toLocaleString(locale(), { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : "");
  const status = $derived.by(() => {
    if (task.state === "proposed") return t("пропонує агент {who}", { who: task.by });
    if (task.state === "open") return t("у черзі");
    if (task.state === "done") return t("зроблено {at}", { at: stamp(task.closed) });
    if (task.state === "failed") return t("не вийшло {at}", { at: stamp(task.closed) });
    if (task.state === "cancelled") return t("знято {at}", { at: stamp(task.closed) });
    if (task.live === "gone") return t("розмову закрито, звіту немає");
    if (task.state === "waiting") return t("агент питає вас");
    if (task.live === "asks") return t("агент просить дозволу в розмові");
    if (task.live === "idle") return t("агент зупинився без звіту: гляньте розмову");
    return silent ? t("у роботі, без вістей від {at}", { at: stamp(task.seen ?? task.taken) }) : t("у роботі");
  });
  async function give() {
    const r = await act({ give: { id: task.id, model, minutes: minutes ?? 0 } }, t("Агент узявся за задачу."));
    if (r) giving = false;
    if (r?.opened) onchat(r.opened);
  }
  async function send() {
    const ask = asked ?? task.ask;
    asked = null; // після відмови людина вже бачить нове питання
    if (await act({ answer: { id: task.id, text: reply, ask } }, t("Відповідь передано."))) reply = "";
  }
</script>

<article class="card glass-2 rise">
  <div class="head">
    <Dot state={dot} size="s" />
    <b class="selectable">{task.name}</b>
    <span class="muted num">№{task.id} · {status}</span>
  </div>
  {#if task.body}<p class="text selectable">{task.body}</p>{/if}
  <p class="muted meta num">
    {(task.who ? t("виконавець: {who}", { who: task.who.name }) + " · " : "") + (task.agent ? t("записав агент {who}", { who: task.by }) : t("від власника")) + " · " + stamp(task.created) + (task.link ? " · " : "")}<span class="selectable">{task.link}</span>
  </p>
  {#if task.note}<p class="muted meta">{task.note}</p>{/if}
  {#if task.said && task.state !== "cancelled"}<p class={["said", "selectable", { ask: task.state === "waiting" }]}>{task.said}</p>{/if}
  {#if task.answer}<p class="muted meta selectable">{t("Ваша відповідь: {a}", { a: task.answer })}</p>{/if}
  {#if task.out}<p class="meta selectable num">{t("Результат: {link}", { link: task.out })}</p>{/if}

  {#if canAct && task.state === "waiting" && task.live !== "gone"}
    <div class="row">
      <input class="grow" bind:value={reply} maxlength={maxSaid} aria-label={t("Відповідь агентові")} placeholder={t("Відповідь агентові")}
             oninput={() => (asked ??= task.ask)} onkeydown={(e) => { if (e.key === "Enter" && !e.isComposing && reply.trim() && !busy) send(); }} />
      <Button kind="accent" disabled={busy || !reply.trim()} onclick={send}>{t("Відповісти")}</Button>
    </div>
  {/if}
  {#if giving && task.state === "open"}
    <div class="row">
      <label><span class="muted">{t("Модель")}</span>
        <select bind:value={model}><option value="">{t("типова")}</option>{#each models as [id, name] (id)}<option value={id}>{name}</option>{/each}</select></label>
      <label><span class="muted">{t("Не довше, хв")}</span><input type="number" min="0" max="240" step="1" bind:value={minutes} placeholder="—" /></label>
      <Button kind="accent" {busy} disabled={busy || badMinutes} onclick={give}>{t("Почати розмову")}</Button>
      <Button kind="ghost" onclick={() => (giving = false)}>{t("Скасувати")}</Button>
    </div>
    <p class="muted meta">{t("Відкриється нова розмова в режимі «питати дозволу». Задача прав не дає: правки файлів і команди чекають на вас.")}</p>
  {/if}
  <div class="row">
    {#if task.who?.chat && task.live !== "gone"}<Button onclick={() => onchat(task.who?.chat ?? "")}>{t("Відкрити розмову")}</Button>{/if}
    {#if canAct}
      {#if task.state === "proposed"}<Button kind="accent" disabled={busy} onclick={() => act({ accept: task.id }, t("Задача в черзі."))}>{t("Погодитись")}</Button>{/if}
      {#if task.state === "open" && !giving}<Button disabled={busy} onclick={offer}>{t("Дати агентові")}</Button>{/if}
      {#if task.state === "open" || held}<Button kind="ghost" disabled={busy} onclick={() => act({ close: { id: task.id, state: "done" } })}>{t("Зроблено")}</Button>{/if}
      {#if held || closed}<Button kind="ghost" disabled={busy} onclick={() => (held ? onrelease(task) : act({ release: task.id }, t("Задача знову в черзі.")))}>{t("Повернути в чергу")}</Button>{/if}
      {#if task.state === "open" || task.state === "proposed"}<Button kind="ghost" disabled={busy} onclick={() => onedit(task)}>{t("Змінити")}</Button>{/if}
      {#if !closed}<Button kind="ghost" disabled={busy} onclick={() => ondrop(task)}>{task.state === "proposed" ? t("Відхилити") : t("Зняти з дошки")}</Button>
      {:else}<Button kind="ghost" disabled={busy} onclick={() => act({ remove: task.id })}>{t("Видалити")}</Button>{/if}
    {/if}
  </div>
</article>

<style>
  .card { border-radius: var(--r-m); padding: var(--s4); display: grid; gap: var(--s2); }
  .head { display: flex; align-items: center; gap: var(--s2); flex-wrap: wrap; }
  .head b { overflow-wrap: anywhere; }
  .text, .said { white-space: pre-wrap; overflow-wrap: anywhere; max-height: 14em; overflow: auto; margin: 0; }
  .said { padding: var(--s2) var(--s3); border-radius: var(--r-s); background: var(--hover); }
  .said.ask { box-shadow: inset 2px 0 0 var(--warn); }
  .meta { font-size: var(--f-xs); margin: 0; overflow-wrap: anywhere; }
  .row { display: flex; gap: var(--s2); flex-wrap: wrap; align-items: flex-end; }
  .row label { display: grid; gap: 4px; font-size: var(--f-xs); min-width: 130px; }
  .grow { flex: 1; min-width: 180px; }
  input { background: var(--hover); border: 0; border-radius: var(--r-s); padding: 6px 10px; color: var(--text); font: inherit; box-shadow: inset 0 0 0 1px var(--line); }
</style>
