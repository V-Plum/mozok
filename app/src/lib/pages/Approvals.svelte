<script lang="ts">
  // Усе, що блокує агента й чекає на власника: запити на схвалення (AH-164) і запити дозволу з розмов (AH-209).
  // Поверх будь-якої сторінки — доки власник не вирішить; `inline` — ті самі картки у потоці сторінки «Вхідні».
  import { fly } from "svelte/transition";
  import { chatPost, core, decideApproval, isWeb, ui, why } from "$lib/core.svelte";
  import { inShell } from "$lib/shell.svelte";
  import { locale, t } from "$lib/i18n.svelte";
  import { toolName } from "$lib/tool";
  import { questionsOf } from "$lib/types";
  import type { Approval, InboxItem } from "$lib/types";
  import SecondOpinion from "$lib/approvals/SecondOpinion.svelte";
  import Params from "$lib/approvals/Params.svelte";
  import { steady } from "$lib/approvals/steady";
  import Button from "$lib/ui/Button.svelte";
  import Diff from "$lib/ui/Diff.svelte";

  let { toast, inline = false, hidden = false, onchat }: {
    toast: (ok: boolean, text: string) => void; inline?: boolean; hidden?: boolean; onchat?: (id: string) => void;
  } = $props();

  const items = $derived(core.state?.approvals ?? []);
  // Запит відкритої розмови видно в її стрічці — поверх неї картку не дублюємо.
  const allAsks = $derived((core.state?.inbox ?? []).filter((i) => i.kind === "ask"));
  const asks = $derived(allAsks.filter((i) => inline || i.chat !== ui.chat));
  const canAct = $derived(!isWeb || core.web.can_act);
  // «Завжди» й «на годину» — сталий дозвіл агентам: це вирішує лише вікно або пристрій із повним рівнем (AH-257).
  const full = $derived(!isWeb || core.web.level === "full");
  let busy = $state<string | null>(null);
  let opened = $state<Record<string, boolean>>({});      // запити, у яких людина відкрила приховані параметри
  const unread = (a: Approval) => !opened[a.id] && !!a.shown_params?.some((p) => p.hidden);
  let now = $state(Date.now() / 1000);
  let seen = new Set<string>();

  $effect(() => {
    const id = setInterval(() => (now = Date.now() / 1000), 5000);
    return () => clearInterval(id);
  });
  // Новий запит — показати вікно (воно може бути сховане в трей) і привернути увагу, не забираючи фокус.
  $effect(() => {
    const all = [...items.map((a) => a.id), ...allAsks.map((a) => a.id)];   // і запит відкритої розмови: вікно може бути в треї
    const fresh = all.filter((id) => !seen.has(id));
    seen = new Set(all);
    if (fresh.length && inShell && !inline) {
      import("@tauri-apps/api/window").then(async ({ getCurrentWindow, UserAttentionType }) => {
        const w = getCurrentWindow();
        await w.show();
        await w.requestUserAttention(UserAttentionType.Informational);
      }).catch(() => {});
    }
  });

  function who(actor: string): string {
    return actor.replace(/^mcp:/, "");
  }
  function left(expires: number): string {
    const m = Math.max(1, Math.min(15, Math.ceil((expires - now) / 60)));
    return t("ще {m} хв", { m });
  }
  function waits(since: number | undefined): string {
    const m = since ? Math.floor((now - since) / 60) : 0;
    return m < 1 ? t("щойно") : t("чекає {m} хв", { m });
  }
  const pretty = (v: unknown) => (typeof v === "string" ? v : JSON.stringify(v, null, 2));
  // Рядок «+…» буває лише у змінах: у YAML так нічого не починається, а «- » — звичайний пункт переліку.
  const diff = (s: string) => /^\+/m.test(s) || !/^[a-z_]+:/m.test(s);
  const code = (s: string) => /^[+\- ]*[a-z_]+:( |$)/m.test(s) && s.includes("\n");
  async function decide(id: string, approve: boolean, always = false, minutes?: number) {
    busy = id;
    try {
      const rec = await decideApproval(id, approve, always, minutes);
      if (rec.granted?.until && rec.ok) toast(true, t("Запам'ятав на годину: потім агенти знову питатимуть."));
      else if (rec.granted?.always && rec.ok) toast(true, t("Запам'ятав: агенти робитимуть це без запиту. Відкликати можна в налаштуваннях."));
      if (!approve) toast(true, t("Запит відхилено."));
      else toast(rec.ok === true, rec.result || (rec.ok ? t("Виконано.") : t("Не вдалося виконати.")));
    } catch (e) {
      toast(false, why(e, t("Не вдалося передати рішення: ядро не відповіло.")));
    } finally {
      busy = null;
    }
  }
  // Одне питання з одним вибором можна закрити просто з картки; складніше — у розмові.
  const quick = (a: InboxItem) => { const qs = questionsOf(a.input); return qs.length === 1 && !qs[0].multiSelect ? qs[0] : null; };
  async function answer(a: InboxItem, allow: boolean, choice?: string) {
    if (!a.chat) return;
    busy = a.id;
    try {
      await chatPost(a.chat, { answer: { req: a.req, allow, ...(choice ? { answers: { "0": choice } } : {}) } });
    } catch (e) {
      toast(false, why(e, t("Не вдалося передати рішення: ядро не відповіло.")));
    } finally {
      busy = null;
    }
  }
</script>

{#if (items.length || asks.length) && !hidden}
  <div class={["stack", { inline }]} aria-live="assertive">
    {#each items as a (a.id)}
      <section class="card glass-3" {@attach steady} transition:fly={{ y: -8, duration: 200 }}>
        <p class="who">{a.chat_title ? t("Розмова «{name}»: агент просить дозволу", { name: a.chat_title }) : t("{name} просить дозволу", { name: who(a.actor) })}<span class="left">{left(a.expires)}</span></p>
        <h3>{a.title}: <span class="target">{a.target}</span></h3>
        {#if a.summary}
          {#if code(a.summary)}
            <!-- Текст автоматизації або зміни в ньому: моноширинно, з кольором доданого й прибраного. -->
            <div class="sum code selectable">{#each a.summary.split("\n") as l, i (i)}<div class={l.startsWith("+") ? "add" : l.startsWith("-") && diff(a.summary) ? "del" : l.startsWith("⚠") ? "warn" : ""}>{l || " "}</div>{/each}</div>
          {:else}<p class="sum selectable">{a.summary}</p>{/if}
        {/if}
        {#if a.shown_params}<Params rows={a.shown_params} raw={a.tool === "action_run" ? a.args?.params : a.args} open={!!opened[a.id]} onopen={() => (opened[a.id] = true)} />{/if}
        {#if a.effects?.length}
          <div class="effects selectable"><span class="muted">{t("Якщо дозволити (стан на {t}):", { t: new Date(a.created * 1000).toLocaleTimeString(locale(), { hour: "2-digit", minute: "2-digit" }) })}</span>
            <ul>{#each a.effects as e, i (i)}<li>{e.note}</li>{/each}</ul></div>
        {/if}
        {#if full}<SecondOpinion id={a.id} opinion={a.opinion} {toast} />{/if}
        {#if canAct && (full || a.tool !== "agent_send")}
          <div class="row">
            <Button onclick={() => decide(a.id, false)} disabled={busy !== null}>{t("Відхилити")}</Button>
            {#if a.rule && full}<Button disabled={busy !== null} onclick={() => decide(a.id, true, true)}>{t("Завжди дозволяти")}</Button>
              <span title={t("Дозволити зараз і годину виконувати цю дію без запиту. Потім агенти знову питатимуть.")}><Button disabled={busy !== null} onclick={() => decide(a.id, true, false, 60)}>{t("На годину")}</Button></span>{/if}
            <Button kind="accent" busy={busy === a.id} disabled={busy !== null || unread(a)} onclick={() => decide(a.id, true)}>{t("Дозволити")}</Button>
          </div>
        {:else}
          <p class="note">{canAct ? t("Це повідомлення одного агента іншому: вирішити запит можна у вікні Mozok або з пристрою з повним рівнем.") : t("Цей пристрій має лише перегляд. Вирішити запит можна на комп'ютері з Mozok.")}</p>
        {/if}
      </section>
    {/each}
    {#each asks as a (a.id)}
      <section class="card glass-3" {@attach steady} transition:fly={{ y: -8, duration: 200 }}>
        {#if a.plan}
          <p class="who">{t("Розмова «{name}»: агент подав план", { name: a.name ?? "" })}<span class="left">{waits(a.since)}</span></p>
          {#if a.body}<div class="sum selectable">{a.body}</div>{/if}
          {#if full}<SecondOpinion id={a.id} opinion={a.opinion} {toast} />{/if}
          <div class="row">
            {#if onchat}<Button kind="accent" disabled={busy !== null} onclick={() => onchat?.(a.chat ?? "")}>{t("Прочитати план у розмові")}</Button>{/if}
          </div>
        {:else if a.question}
          <p class="who">{t("Розмова «{name}»: агент питає", { name: a.name ?? "" })}<span class="left">{waits(a.since)}</span></p>
          {#each questionsOf(a.input) as q, k (k)}<h3 class="selectable">{q.question}</h3>{/each}
          <div class="row">
            {#if onchat}<Button kind="ghost" disabled={busy !== null} onclick={() => onchat?.(a.chat ?? "")}>{quick(a) && canAct ? t("Відкрити розмову") : t("Відповісти в розмові")}</Button>{/if}
            {#if canAct}{#each quick(a)?.options ?? [] as o, n (n)}
              <span title={o.description}><Button disabled={busy !== null} onclick={() => answer(a, true, o.label)}>{o.label}</Button></span>
            {/each}{/if}
          </div>
        {:else}
        <p class="who">{t("Розмова «{name}»: агент просить дозволу", { name: a.name ?? "" })}<span class="left">{waits(a.since)}</span></p>
        <h3>{toolName(a.tool)}</h3>
        {#if a.diff}<div class="dbox"><Diff diff={a.diff} limit={14} /></div>{/if}
        {#if a.diff ? a.diff.cut || a.diff.more : a.input != null}<div class="sum code selectable">{pretty(a.input)}</div>{/if}
        {#if a.cut}<p class="note">{t("Запит завеликий для картки: частину тут не видно. Прочитайте його в розмові й дозвольте там.")}</p>{/if}
        {#if full}<SecondOpinion id={a.id} opinion={a.opinion} {toast} />{/if}
        {#if canAct}
          <div class="row">
            {#if onchat}<Button kind={a.cut ? "accent" : "ghost"} disabled={busy !== null} onclick={() => onchat?.(a.chat ?? "")}>{t("Відкрити розмову")}</Button>{/if}
            <Button onclick={() => answer(a, false)} disabled={busy !== null}>{t("Відмовити")}</Button>
            {#if !a.cut}<Button kind="accent" busy={busy === a.id} disabled={busy !== null} onclick={() => answer(a, true)}>{t("Дозволити")}</Button>{/if}
          </div>
        {:else}
          <p class="note">{t("Цей пристрій має лише перегляд. Вирішити запит можна на комп'ютері з Mozok.")}</p>
        {/if}
        {/if}
      </section>
    {/each}
  </div>
{/if}

<style>
  .stack {
    position: fixed; top: var(--s5); right: var(--s5); z-index: 34; display: grid; gap: var(--s2);
    width: min(480px, calc(100vw - 2 * var(--s3))); max-height: calc(100vh - 2 * var(--s5)); overflow-y: auto;
  }
  .stack.inline { position: static; width: auto; max-height: none; overflow: visible; gap: var(--s3); }
  .card { background: rgb(var(--surface) / 0.97); padding: var(--s4); border-radius: var(--r-m); box-shadow: inset 0 0 0 1px var(--accent), var(--shadow, 0 8px 30px rgb(0 0 0 / 0.25)); }
  .inline .card { box-shadow: inset 0 0 0 1px var(--warn); }
  .who { display: flex; justify-content: space-between; gap: var(--s3); margin: 0; color: var(--muted); font-size: 0.85rem; }
  .left { white-space: nowrap; }
  h3 { margin: var(--s1) 0 0; font-size: 1rem; font-weight: 600; overflow-wrap: anywhere; }
  .target { font-weight: 400; }
  .effects { margin-top: var(--s2); font-size: 0.9rem; max-height: 9.5em; overflow-y: auto; overflow-wrap: anywhere; }
  .effects ul { margin: 2px 0 0; padding-left: 1.1em; }
  .sum { margin: var(--s2) 0 0; color: var(--muted); font-size: 0.9rem; max-height: 9.5em; overflow-y: auto; overflow-wrap: anywhere; white-space: pre-wrap; }
  .code { font-family: ui-monospace, "Cascadia Mono", Consolas, monospace; font-size: 0.8rem; line-height: 1.45; max-height: min(46vh, 30em); color: var(--text); }
  .dbox { margin-top: var(--s2); }
  .add { color: var(--ok); }
  .del { color: var(--crit); }
  .warn { font-family: "Segoe UI Variable Text", "Segoe UI", system-ui, sans-serif; font-size: 0.85rem; color: var(--warn); }
  .note { margin: var(--s3) 0 0; color: var(--muted); font-size: 0.85rem; }
  .row { display: flex; flex-wrap: wrap; justify-content: flex-end; gap: var(--s2); margin-top: var(--s3); }
  @media (max-width: 720px) {
    .stack { top: calc(var(--s3) + env(safe-area-inset-top)); left: var(--s3); right: var(--s3); width: auto; }
    .inline .row > :global(*) { flex: 1 1 auto; }
    .inline .row > :global(.ghost) { order: 1; flex-basis: 100%; }   /* рішення — поруч, перехід у розмову — під ними */
    .inline .row :global(.btn) { min-height: 44px; }
    .inline .row > span :global(.btn) { width: 100%; }
  }
</style>
