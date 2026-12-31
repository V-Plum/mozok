<script lang="ts">
  // Один запис стрічки, крім карток дій: слова людини й агента, роздуми, підсумок ходу, службові позначки.
  import { budgetWhy } from "$lib/budget";
  import { t } from "$lib/i18n.svelte";
  import type { Block } from "./blocks";
  import Markdown from "./Markdown.svelte";
  import { hhmm, num, sizeOf, took } from "./names";

  let { b, busy, locked, thumb, onzoom, onundo, onbranch }: {
    b: Block; busy: boolean; locked: boolean; thumb: (node: HTMLImageElement, name: string) => void;
    onzoom: (src: string | null) => void; onundo: (seq: number) => void; onbranch: (seq: number) => void;
  } = $props();
</script>

{#if b.kind === "user"}
  <!-- Довідка від ядра (AH-212) — окреме поле події, не слова людини; текст — дослівно те, що отримав агент. -->
  {#if b.ev.context}<details class="snap"><summary class="muted">{t("Агент отримав довідку від Mozok")}</summary><pre class="selectable">{b.ev.context}</pre></details>{/if}
  <div class="msg user" data-seq={b.ev.seq}>
    {#if b.ev.files?.length}
      <div class="files">
        {#each b.ev.files as f (f.path)}
          {#if f.thumb && f.file}
            <button class="shot" title={f.name + " · " + sizeOf(f.bytes)} onclick={(e) => onzoom((e.currentTarget.firstElementChild as HTMLImageElement).src || null)}><img {@attach (node: HTMLImageElement) => thumb(node, f.file ?? "")} alt={f.name} /></button>
          {:else}
            <span class="file" title={f.path}><i>{f.image ? "▣" : "▤"}</i>{f.name}<small class="muted num">{sizeOf(f.bytes)}</small></span>
          {/if}
        {/each}
      </div>
    {/if}
    {#if b.ev.text}<div class={["bubble", "selectable", { pend: b.state === "queued" && busy }]}>{b.ev.text}</div>{/if}<span class="meta muted num">{#if b.state === "queued" && busy}<span title={t("Агент побачить повідомлення, щойно закінчить поточний крок.")}>{t("у черзі")} · </span>{:else if b.state === "lost"}<span class="lost" title={t("Хід перервано раніше, ніж агент дійшов до цього повідомлення. Надішліть його ще раз.")}>{t("агент не побачив")} · </span>{/if}{b.ev.by && b.ev.by !== "ui" ? b.ev.by.replace(/^web:/, "") + " · " : ""}{hhmm(b.ev.t)}</span>
    {#if !locked}
      <span class="acts">
        <button disabled={busy} title={busy ? t("Дочекайтесь кінця ходу або зупиніть його") : t("Повернути файли до стану перед цим повідомленням. Команди оболонки й дії в домі не скасовуються.")} onclick={() => onundo(b.ev.seq)}>{t("Скасувати правки відтоді")}</button>
        <button title={t("Нова розмова, що починається з переказу цієї до цього повідомлення")} onclick={() => onbranch(b.ev.seq)}>{t("Гілка звідси")}</button>
      </span>
    {/if}</div>
{:else if b.kind === "text"}
  <Markdown text={b.ev.text ?? ""} seq={b.ev.seq} />
{:else if b.kind === "thought"}
  {#if b.ev.text}
    <details class="thought muted"><summary>{b.ev.ms ? t("Думав {n}", { n: took(b.ev.ms) }) : t("Думав")}</summary><div class="selectable">{b.ev.text}</div></details>
  {:else}
    <div class="thought muted num">{b.ev.ms ? t("Думав {n}", { n: took(b.ev.ms) }) : t("Думав")}</div>
  {/if}
{:else if b.kind === "result"}
  <div class={["turn", "muted", "num", { bad: !b.ev.ok }]}><span></span>{b.ev.budget ? t("зупинено за бюджетом") + ": " + budgetWhy(b.ev.budget) : b.ev.stopped ? t("зупинено") : b.ev.ok ? t("готово") : t("хід завершився з помилкою")} · {took(b.ev.ms)}{b.ev.out_tokens ? " · " + t("{n} токенів відповіді", { n: num(b.ev.out_tokens) }) : ""} · {hhmm(b.ev.t)}<span></span></div>
  {#if !b.ev.ok && b.ev.text}<div class="msg err selectable">{b.ev.text}</div>{/if}
{:else if b.kind === "error"}
  <div class="msg err selectable" data-seq={b.ev.seq}>{b.ev.text}</div>
{:else if b.kind === "undo"}
  <div class="compact" role="note">
    <b>{t("Правки файлів скасовано")}</b>
    <span class="muted">{t("Повернуто: {a}, прибрано створених: {b}, лишилось як є: {c}", { a: b.ev.restored?.length ?? 0, b: b.ev.deleted?.length ?? 0, c: b.ev.skipped?.length ?? 0 })}</span>
    <details class="undone"><summary class="muted">{t("Які файли")}</summary>
      <ul class="selectable">
        {#each b.ev.restored ?? [] as p (p)}<li>{t("повернуто")}: {p}</li>{/each}
        {#each b.ev.deleted ?? [] as p (p)}<li>{t("прибрано")}: {p}</li>{/each}
        {#each b.ev.skipped ?? [] as s (s.path)}<li>{t("лишилось")}: {s.path} — {s.reason}</li>{/each}
      </ul>
      {#if b.ev.kept}<p class="muted selectable">{t("Версії до скасування")}: {b.ev.kept}</p>{/if}
    </details>
  </div>
{:else if b.kind === "branch"}
  <div class="compact" role="note">
    <b>{t("Гілка розмови «{title}»", { title: b.ev.title ?? "" })}</b>
    <span class="muted">{t("З першим повідомленням агент отримає переказ тієї розмови до місця відгалуження, а не повну її пам'ять.")}</span>
  </div>
{:else if b.kind === "compact"}
  <div class="compact" role="note">
    <b>{b.ev.manual ? t("Розмову стиснуто на ваше прохання") : t("Розмову стиснуто: контекст заповнився")}</b>
    <span class="muted">{b.ev.tokens ? t("Було {n} токенів. Сказане вище агент далі пам'ятає лише в короткому переказі.", { n: num(b.ev.tokens) }) : t("Сказане вище агент далі пам'ятає лише в короткому переказі.")}</span>
  </div>
{:else if b.kind === "snapshot"}
  <!-- Текст знімка — українською: це дослівно те, що отримав агент. -->
  <details class="snap"><summary class="muted">{t("Агент отримав знімок стану дому")}</summary><pre class="selectable">{b.ev.text}</pre></details>
{:else}
  <div class="turn muted"><span></span>{b.ev.text}<span></span></div>
{/if}

<style>
  .files { display: flex; flex-wrap: wrap; gap: 6px; justify-content: flex-end; }
  .file { display: inline-flex; align-items: center; gap: 6px; padding: 4px 10px; border-radius: 10px; background: var(--hover); box-shadow: inset 0 0 0 1px var(--line); font-size: var(--f-xs); max-width: 280px; }
  .file i { font-style: normal; color: var(--accent); }
  .shot { border: 0; padding: 0; background: var(--hover); border-radius: 12px; overflow: hidden; box-shadow: inset 0 0 0 1px var(--line); min-width: 56px; min-height: 56px; cursor: zoom-in; }
  .shot img { display: block; max-width: 220px; max-height: 160px; object-fit: cover; }
  .compact { align-self: stretch; display: grid; gap: 2px; justify-items: center; text-align: center; padding: var(--s2) var(--s3); font-size: var(--f-xs);
             border-block: 1px dashed color-mix(in oklch, var(--warn) 55%, transparent); }
  .compact b { font-weight: 600; color: var(--warn); }
  .snap { align-self: center; max-width: min(720px, 100%); font-size: var(--f-xs); }
  .snap summary { cursor: pointer; text-align: center; }
  .snap pre { white-space: pre-wrap; overflow-wrap: anywhere; margin: var(--s2) 0 0; padding: var(--s3); border-radius: 10px; background: color-mix(in srgb, var(--text) 5%, transparent); }
  .msg { max-width: 860px; line-height: 1.55; animation: rise 260ms var(--ease) both; }
  .msg.user { align-self: flex-end; display: grid; justify-items: end; gap: 2px; }
  .acts { display: flex; gap: var(--s3); opacity: 0; transition: opacity var(--t-fast) var(--ease); }
  .msg.user:hover .acts, .msg.user:focus-within .acts { opacity: 1; }
  .acts button { border: 0; background: none; padding: 0; font-size: 11px; color: var(--muted); text-decoration: underline; text-underline-offset: 2px; }
  .acts button:hover:not(:disabled) { color: inherit; }
  .acts button:disabled { opacity: 0.5; text-decoration: none; }
  @media (hover: none) { .acts { opacity: 1; } }
  .undone { justify-self: stretch; text-align: left; }
  .undone ul { margin: var(--s1) 0 0; padding-left: var(--s4); overflow-wrap: anywhere; }
  .bubble { background: var(--accent-soft); border-radius: 18px 18px 4px 18px; padding: var(--s2) var(--s4); white-space: pre-wrap; overflow-wrap: anywhere; }
  .meta { font-size: 11px; }
  .msg.err { background: color-mix(in oklch, var(--crit) 14%, transparent); border-radius: var(--r-s); padding: var(--s2) var(--s3); white-space: pre-wrap; }
  .turn { display: flex; align-items: center; gap: var(--s3); font-size: 11px; margin: var(--s1) 0; }
  .turn span { flex: 1; height: 1px; background: var(--line); }
  .turn.bad { color: var(--crit); }
  pre { margin: 0; padding: var(--s2) var(--s3); border-radius: 10px; background: color-mix(in srgb, var(--text) 5%, transparent); font-family: var(--mono, ui-monospace, Consolas, monospace); font-size: var(--f-xs); white-space: pre-wrap; overflow-wrap: anywhere; max-height: 320px; overflow-y: auto; }
  .thought { font-size: 12px; padding-left: var(--s3); border-left: 2px solid var(--line); }
  .thought summary { cursor: pointer; }
  .thought div { white-space: pre-wrap; margin-top: var(--s1); }
  .bubble.pend { opacity: 0.6; box-shadow: inset 0 0 0 1px var(--line); }
  .lost { color: var(--warn); }
  @media (max-width: 760px) {
    .acts button { min-height: 32px; }
  }
</style>
