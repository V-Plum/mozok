<script lang="ts">
  // Картка дії агента: виклик інструмента, субагент, запит дозволу, питання з варіантами, план.
  import { slide } from "svelte/transition";
  import { t } from "$lib/i18n.svelte";
  import { prefs } from "$lib/prefs.svelte";
  import { toolName } from "$lib/tool";
  import type { Opinion } from "$lib/approvals/opinion";
  import { steady } from "$lib/approvals/steady";
  import SecondOpinion from "$lib/approvals/SecondOpinion.svelte";
  import { questionsOf } from "$lib/types";
  import type { AgentQuestion } from "$lib/types";
  import Button from "$lib/ui/Button.svelte";
  import Diff from "$lib/ui/Diff.svelte";
  import { agentKind, agentLine, isAgent, peek, pretty, tid, toolLine, type Replies, type ToolBlock } from "./blocks";
  import Markdown from "./Markdown.svelte";
  import { num } from "./names";

  // open і replies живуть у сторінці: розгорнуте й недописане лишаються, коли перемикають розмови.
  let { b, waiting, busy, canAct, open = $bindable(), replies = $bindable(), post, toast, chat, opinion }: {
    b: ToolBlock; waiting: boolean; busy: boolean; canAct: boolean; open: Record<string, boolean>; replies: Replies;
    post: (body: Record<string, unknown>) => Promise<boolean>; toast: (ok: boolean, text: string) => void; chat: string; opinion?: Opinion;
  } = $props();

  // Правка файла: показуємо «було / стало», а не дані інструмента. Поки чекаємо на рішення — диф самого запиту: він про всі файли.
  const diffOf = (b: ToolBlock) => (waiting ? b.ask?.diff ?? b.ev.diff : b.ev.diff ?? b.ask?.diff);
  const rawToo = (b: ToolBlock) => !!(diffOf(b)?.cut || diffOf(b)?.more || (waiting && !b.ask?.diff));   // диф неповний — сирі дані інструмента теж на виду
  const net = $derived(b.ask?.name === "CodexNetwork");   // дозвіл на мережу — лише до цієї адреси (AH-345)
  const host = $derived(String((b.ask?.input as { host?: unknown } | undefined)?.host ?? ""));
  const whole = $derived(b.ask?.exact === undefined);   // «завжди» — на інструмент; для командного рядка — лише на саму команду (AH-324)
  // Питання агента з варіантами (AH-222): вибір кнопками, свій варіант — текстом. Одне питання з одним вибором — одразу.
  const qk = (b: ToolBlock, k: number) => (b.ask?.req ?? "") + ":" + k;
  const qValue = (b: ToolBlock, k: number) => [...(replies.picks[qk(b, k)] ?? []), (replies.own[qk(b, k)] ?? "").trim()].filter(Boolean).join(", ");
  const qReady = (b: ToolBlock) => questionsOf(b.ask?.input).every((_, k) => qValue(b, k));
  function qPick(b: ToolBlock, k: number, q: AgentQuestion, label: string) {
    const key = qk(b, k), cur = replies.picks[key] ?? [];
    if (q.multiSelect) replies.picks[key] = cur.includes(label) ? cur.filter((x) => x !== label) : [...cur, label];
    else {
      replies.picks[key] = [label];
      replies.own[key] = "";
      if (questionsOf(b.ask?.input).length === 1) qSend(b);
    }
  }
  async function qSend(b: ToolBlock, skip = false) {
    const req = b.ask?.req ?? "";
    if (replies.sent[req] || (!skip && !qReady(b))) return;
    replies.sent[req] = true;
    await post({ answer: skip ? { req, allow: false }
      : { req, allow: true, answers: Object.fromEntries(questionsOf(b.ask?.input).map((_, k) => [String(k), qValue(b, k)])) } });
    delete replies.sent[req];
  }
  // План агента (AH-223): затвердити або повернути із зауваженнями. Правил «завжди» для плану не буває.
  async function planSend(b: ToolBlock, allow: boolean) {
    const req = b.ask?.req ?? "";
    if (replies.sent[req]) return;
    replies.sent[req] = true;
    const note = (replies.remarks[req] ?? "").trim();
    const sent = await post({ answer: { req, allow, ...(allow ? {} : { message: note }) } });
    // Затвердили із зауваженнями — вони не губляться: ідуть агентові окремим повідомленням одразу після згоди.
    if (sent && allow && note) await post({ send: t("Зауваження до затвердженого плану:") + "\n" + note });
    if (sent) delete replies.remarks[req];
    delete replies.sent[req];
  }
</script>

{#snippet second()}<SecondOpinion id={`ask:${chat}:${b.ask?.req ?? ""}`} {opinion} {toast} />{/snippet}

<div data-seq={b.ev.seq} class={["tool", { waiting: waiting, bad: b.result && !b.result.ok, sub: isAgent(b) }]}>
  <button class="thead" onclick={() => (open[tid(b)] = !open[tid(b)])} aria-expanded={!!open[tid(b)]}>
    <span class="mark">{#if waiting}?{:else if !b.result}<i class="spin"></i>{:else if b.result.ok}✓{:else}!{/if}</span>
    {#if isAgent(b)}
      <b>{t("Субагент")}{agentKind(b.ev) ? " · " + agentKind(b.ev) : ""}</b>
      <span class="muted line plain selectable">{agentLine(b.ev)}</span>
      <span class="muted num">{[!b.result ? (busy ? t("працює") : t("перервано")) : b.result.ok ? t("готово") : t("помилка"), b.children.length ? t("кроків: {n}", { n: b.children.filter((c) => c.kind === "tool").length }) : ""].filter(Boolean).join(" · ")}</span>
    {:else if b.ev.name === "ExitPlanMode"}
      <b>{t("План агента")}</b>
      <span class="muted line plain">{waiting ? t("чекає вашого рішення") : b.answer?.allow ? t("затверджено") : b.answer && b.answer.by !== "mozok" ? t("повернено на доопрацювання") : t("без відповіді")}</span>
    {:else if b.ev.name === "AskUserQuestion"}
      <b>{t("Питання агента")}</b>
      <span class="muted line plain selectable">{questionsOf(b.ev.input)[0]?.question ?? ""}</span>
    {:else}
      <b>{toolName(b.ev.name)}</b>
      <span class="muted line selectable">{toolLine(b.ev)}</span>
      {#if b.auto}<span class="muted rule" title={b.auto.temp ? t("Дозволено без запиту: для цього інструмента в розмові діє тимчасовий дозвіл.") : t("Дозволено без запиту: для цього інструмента чи цієї команди в розмові є правило «завжди дозволяти».")}>{b.auto.temp ? t("за тимчасовим дозволом") : t("за правилом")}</span>{/if}
      {#if b.children.length}<span class="muted num">{t("кроків: {n}", { n: b.children.filter((c) => c.kind === "tool").length })}</span>{/if}
    {/if}
  </button>
  {#if b.ask?.plan}
    <div class="askbox" {@attach waiting && steady}>
      {#if b.ask.plan_text}
        <Markdown plan text={b.ask.plan_text} folded={!waiting && !open[tid(b)]} />
        {#if b.ask.plan_cut}<span class="muted">{t("План задовгий: показано початок. Повний текст — у файлі плану, який назвав агент.")}</span>{/if}
      {:else}<span class="muted">{t("Агент просить вийти з режиму плану, але тексту плану не подав.")}</span>{/if}
      {#if waiting}
        {#if canAct}
          {@render second()}
          <textarea class="qown" rows="2" maxlength="2000" placeholder={t("Зауваження до плану (якщо повертаєте на доопрацювання)")} bind:value={replies.remarks[b.ask.req ?? ""]}></textarea>
          <div class="row">
            <span title={t("Агент вийде з режиму плану й почне роботу. Про кожну правку файла чи команду він далі питатиме дозволу.")}>
              <Button kind="accent" disabled={replies.sent[b.ask.req ?? ""]} onclick={() => planSend(b, true)}>{(replies.remarks[b.ask.req ?? ""] ?? "").trim() ? t("Затвердити із зауваженнями") : t("Затвердити план")}</Button></span>
            <span title={t("Агент лишиться в режимі плану, отримає ваші зауваження й подасть план знову.")}>
              <Button disabled={replies.sent[b.ask.req ?? ""]} onclick={() => planSend(b, false)}>{t("Доопрацювати")}</Button></span>
          </div>
        {:else}<span class="muted">{t("Відповісти може лише пристрій із правом на дії.")}</span>{/if}
      {:else if b.answer && !b.answer.allow}
        <span class="muted selectable">{b.answer.by === "mozok" ? (b.answer.message ?? t("Без відповіді.")) : t("Ви повернули план на доопрацювання.")}</span>
      {/if}
    </div>
  {:else if waiting && b.ask?.question}
    <div class="askbox" transition:slide={{ duration: prefs.motion ? 160 : 0 }}>
      {#each questionsOf(b.ask.input) as q, k (k)}
        <div class="q">
          <span class="qh">{#if q.header}<i class="chip">{q.header}</i>{/if}<b class="selectable">{q.question}</b>{#if q.multiSelect}<small class="muted">{t("можна кілька")}</small>{/if}</span>
          <div class="qopts">
            {#each q.options as o, n (n)}
              <button class={["qopt", { on: (replies.picks[qk(b, k)] ?? []).includes(o.label) }]} disabled={!canAct || replies.sent[b.ask.req ?? ""]} onclick={() => qPick(b, k, q, o.label)}>
                <b>{o.label}</b>{#if o.description && o.description !== o.label}<small class="muted">{o.description}</small>{/if}
              </button>
            {/each}
          </div>
          {#if canAct}
            <input class="qown" placeholder={t("Свій варіант")} spellcheck="false" maxlength="2000" value={replies.own[qk(b, k)] ?? ""}
                   oninput={(e) => { replies.own[qk(b, k)] = e.currentTarget.value; if (!q.multiSelect && e.currentTarget.value.trim()) replies.picks[qk(b, k)] = []; }}
                   onkeydown={(e) => { if (e.key === "Enter" && !e.isComposing) { e.preventDefault(); qSend(b); } }} />
          {/if}
        </div>
      {/each}
      {#if canAct}
        <div class="row">
          <Button kind="accent" disabled={!qReady(b) || replies.sent[b.ask.req ?? ""]} onclick={() => qSend(b)}>{t("Відповісти")}</Button>
          <span title={t("Агент дізнається, що ви не відповіли, і вирішить сам або спитає інакше.")}><Button kind="ghost" disabled={replies.sent[b.ask.req ?? ""]} onclick={() => qSend(b, true)}>{t("Пропустити")}</Button></span>
        </div>
      {:else}<span class="muted">{t("Відповісти може лише пристрій із правом на дії.")}</span>{/if}
    </div>
  {:else if b.ask?.question && b.answer}
    <div class="qdone">
      {#if b.answer.allow && b.answer.answers}
        {#each Object.entries(b.answer.answers) as [q, a] (q)}<div><span class="muted selectable">{q}</span> <b class="selectable">{a}</b></div>{/each}
      {:else}<span class="muted">{b.answer.by === "mozok" ? (b.answer.message ?? t("Без відповіді.")) : t("Ви пропустили питання.")}</span>{/if}
    </div>
  {:else if waiting}
    <div class="askbox" {@attach steady} transition:slide={{ duration: prefs.motion ? 160 : 0 }}>
      <span>{t("Агент просить дозволу на цю дію.")}</span>
      {#if diffOf(b)}<Diff diff={diffOf(b)!} limit={40} />{/if}
      {#if !diffOf(b) || rawToo(b)}<pre class="selectable">{pretty(b.ask?.input)}</pre>{/if}
      {#if canAct}
        {@render second()}
        <div class="row">
          <Button kind="accent" onclick={() => post({ answer: { req: b.ask?.req, allow: true } })}>{t("Дозволити")}</Button>
          <Button onclick={() => post({ answer: { req: b.ask?.req, allow: false } })}>{t("Відмовити")}</Button>
          {#if b.ask?.name && !b.ask.once}
            {#if b.ask.exact !== false && !b.ask.full}
            <span title={net ? t("Дозволити зараз і більше не питати про мережу до цієї адреси в цій розмові; будь-яка інша адреса знову спитає. Правило можна зняти в шапці розмови.") : whole ? t("Дозволити зараз і більше не питати про цей інструмент у цій розмові. Правило можна зняти в шапці розмови. У розмові доручення дозвіл діє й у наступних його запусках, якщо так вибрано в «Налаштуваннях» → «Безпека».")
              : t("Дозволити зараз і більше не питати про цю саму команду в цій розмові; будь-яка інша знову спитає. Правило можна зняти в шапці розмови. У розмові доручення дозвіл діє й у наступних його запусках, якщо так вибрано в «Налаштуваннях» → «Безпека».")}>
              <Button kind="ghost" onclick={() => post({ answer: { req: b.ask?.req, allow: true, always: true } })}>{net ? t("Завжди дозволяти мережу до {host}", { host }) : whole ? t("Завжди дозволяти {tool}", { tool: toolName(b.ask.name) }) : t("Завжди дозволяти цю команду")}</Button>
            </span>
            {/if}
            <span title={net ? t("Дозволити зараз і годину не питати про мережу до цієї адреси. Потім агент знову питатиме.") : whole ? t("Дозволити зараз і годину не питати про цей інструмент у цій розмові. Потім агент знову питатиме.") : t("Дозволити зараз і годину не питати про жодну команду цього інструмента в цій розмові. Потім агент знову питатиме.")}>
              <Button kind="ghost" onclick={() => post({ answer: { req: b.ask?.req, allow: true, minutes: 60 } })}>{whole || net ? t("На годину") : t("Будь-які команди на годину")}</Button>
            </span>
            {#if b.ask.full}<span class="muted">{t("Назавжди не дозволити: перелік сталих дозволів цієї розмови повний. Зніміть зайві в шапці розмови.")}</span>
            {:else if b.ask.exact === false}<span class="muted">{t("Назавжди не дозволити: команда задовга або її не видно повністю.")}</span>{/if}
          {/if}
        </div>
      {:else}<span class="muted">{t("Відповісти може лише пристрій із правом на дії.")}</span>{/if}
    </div>
  {:else if b.answer && !b.answer.allow}
    <div class="denied muted">{b.answer.by === "mozok" ? (b.answer.message ?? t("Відмовлено.")) : t("Ви відмовили.")}</div>
  {/if}
  {#if diffOf(b) && !waiting}
    <div class="dbox"><Diff diff={diffOf(b)!} limit={open[tid(b)] ? 60 : 8} /></div>
  {/if}
  {#if !open[tid(b)] && b.result && !isAgent(b) && !b.ask?.plan && (b.result.text ?? "").trim() && (!diffOf(b) || !b.result.ok)}
    <pre class={["peek", "muted", { bad: !b.result.ok }]}>{peek(b.result.text)}</pre>
  {/if}
  {#if open[tid(b)]}
    <div class="tbody" transition:slide={{ duration: prefs.motion ? 160 : 0 }}>
      {#if (!diffOf(b) || rawToo(b)) && !b.ask?.plan}<pre class="selectable">{pretty(b.ev.input)}</pre>{/if}
      {#each b.children as c (c.seq)}
        <div class="child muted">{#if c.kind === "tool"}<b>{toolName(c.name)}</b> {toolLine(c)}{:else}{(c.text ?? "").slice(0, 400)}{/if}</div>
      {/each}
      {#if b.result && !b.ask?.plan}
        <pre class={["selectable", "res", { bad: !b.result.ok }]}>{b.result.text || t("(без виводу)")}{b.result.more ? "\n" + t("…і ще {n} символів", { n: num(b.result.more) }) : ""}</pre>
      {/if}
    </div>
  {/if}
</div>

<style>
  .chip { display: inline-flex; align-items: center; gap: 6px; padding: 2px 10px; border-radius: 999px; border: 0; background: var(--hover); color: var(--muted); font-size: var(--f-xs); box-shadow: inset 0 0 0 1px var(--line); }
  .rule { font-size: 11px; white-space: nowrap; }
  .tool.sub { background: color-mix(in oklch, var(--accent) 7%, var(--hover)); box-shadow: inset 2px 0 0 var(--accent), inset 0 0 0 1px var(--line); }
  .line.plain { font-family: inherit; }
  input { background: var(--hover); border: 0; border-radius: var(--r-s); padding: 6px 10px; color: var(--text); font: inherit; box-shadow: inset 0 0 0 1px var(--line); }
  .tool { max-width: 860px; border-radius: var(--r-s); box-shadow: inset 0 0 0 1px var(--line); background: var(--hover); overflow: hidden; animation: rise 220ms var(--ease) both; }
  .tool.waiting { box-shadow: inset 0 0 0 1.5px var(--warn), 0 0 22px color-mix(in oklch, var(--warn) 22%, transparent); }
  .tool.bad .mark { color: var(--crit); }
  .thead { display: flex; align-items: center; gap: var(--s2); width: 100%; padding: 7px var(--s3); border: 0; background: none; text-align: left; font-size: var(--f-s); }
  .thead b { font-weight: 600; white-space: nowrap; }
  .line { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-family: var(--mono, ui-monospace, Consolas, monospace); font-size: var(--f-xs); }
  .mark { width: 16px; text-align: center; color: var(--ok); font-weight: 700; flex: none; }
  .waiting .mark { color: var(--warn); }
  .spin { display: inline-block; width: 10px; height: 10px; border-radius: 50%; border: 2px solid var(--line); border-top-color: var(--accent); animation: spin 0.8s linear infinite; }
  .tbody, .askbox { padding: 0 var(--s3) var(--s3); display: grid; grid-template-columns: minmax(0, 1fr); gap: var(--s2); }
  .askbox .row { display: flex; flex-wrap: wrap; gap: var(--s2); }
  .dbox { padding: 0 var(--s3) var(--s2); }
  .q { display: grid; gap: var(--s2); }
  .q + .q { padding-top: var(--s2); border-top: 1px solid var(--line); }
  .qh { display: flex; align-items: baseline; flex-wrap: wrap; gap: var(--s2); }
  .qh i { font-style: normal; }
  .qh small { font-size: 11px; }
  .qopts { display: flex; flex-wrap: wrap; gap: var(--s2); }
  .qopt { display: grid; gap: 1px; text-align: left; max-width: 320px; padding: 6px 12px; border: 0; border-radius: 12px; background: rgb(var(--surface)); color: var(--text); box-shadow: inset 0 0 0 1px var(--line); transition: box-shadow var(--t-fast), background var(--t-fast); }
  .qopt:hover:not(:disabled) { box-shadow: inset 0 0 0 1.5px var(--accent); }
  .qopt.on { background: var(--accent-soft); box-shadow: inset 0 0 0 1.5px var(--accent); }
  .qopt b { font-weight: 600; font-size: var(--f-s); }
  .qopt small { font-size: 11px; line-height: 1.35; }
  .qown { max-width: 420px; font-size: var(--f-s); }
  .qdone { padding: 0 var(--s3) var(--s2) calc(var(--s3) + 24px); font-size: var(--f-xs); display: grid; gap: 2px; }
  .denied { padding: 0 var(--s3) var(--s2) calc(var(--s3) + 24px); font-size: var(--f-xs); }
  pre { margin: 0; padding: var(--s2) var(--s3); border-radius: 10px; background: color-mix(in srgb, var(--text) 5%, transparent); font-family: var(--mono, ui-monospace, Consolas, monospace); font-size: var(--f-xs); white-space: pre-wrap; overflow-wrap: anywhere; max-height: 320px; overflow-y: auto; }
  pre.res.bad { box-shadow: inset 2px 0 0 var(--crit); }
  .child { font-size: var(--f-xs); padding-left: var(--s3); border-left: 2px solid var(--line); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .peek { margin: 0; padding: 0 var(--s3) var(--s2) calc(var(--s3) + 22px); font-size: 11px; line-height: 1.45; white-space: pre-wrap; overflow-wrap: anywhere; max-height: 5em; overflow: hidden; }
  .peek.bad { color: var(--crit); }
  textarea { flex: 1; resize: none; background: var(--hover); border: 0; border-radius: 16px; padding: 9px 14px; color: var(--text); font: inherit; font-size: var(--f-m); line-height: 1.4; box-shadow: inset 0 0 0 1px var(--line); max-height: 220px; }
  textarea:focus { outline: none; box-shadow: inset 0 0 0 1.5px var(--accent); }
  @keyframes spin { to { transform: rotate(360deg); } }
  @media (max-width: 760px) {
    textarea { min-width: 0; min-height: 44px; }
    .qopts { display: grid; }
    .qopt { max-width: none; min-height: 44px; }
  }
</style>
