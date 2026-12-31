<script lang="ts">
  // Телефон (AH-274): усе другорядне з шапки розмови — в одному аркуші.
  import { budgetText } from "$lib/budget";
  import { t } from "$lib/i18n.svelte";
  import type { ChatMeta, ChatsInfo, ChatView } from "$lib/types";
  import Limits from "./Limits.svelte";
  import { effortName, limitName, limitTip, modeName, sizeOf } from "./names";

  let { current, view, busy, canAct, canExport, isCodex, ctx, quota, planTitle, staleLimits, temps, offer, modesOf, pickModel, post, onclose, onfind, onexport, onrename, onbudget, onrules, onend }: {
    current: ChatMeta; view: ChatView | null; busy: boolean; canAct: boolean; canExport: boolean; isCodex: boolean; ctx: number | null;
    quota: ChatsInfo["limits"] | undefined; planTitle: string; staleLimits: string; temps: number;
    offer: (provider: string | undefined, model: string) => { models: { id: string; title: string }[]; efforts: string[] };
    modesOf: (role?: string) => string[]; pickModel: (model: string) => void; post: (body: Record<string, unknown>) => Promise<boolean>;
    onclose: () => void; onfind: () => void; onexport: () => void; onrename: () => void; onbudget: () => void; onrules: () => void; onend: () => void;
  } = $props();
</script>

<div class="list">
  <button class="chat" onclick={() => { onclose(); onfind(); }}><span class="plus">⌕</span><span class="name">{t("Шукати в розмові")}</span></button>
  <button class="chat" disabled={!canExport} onclick={() => { onclose(); onexport(); }}><span class="plus">⇩</span><span class="name">{t("Експорт розмови")}</span></button>
  {#if canAct}
    <button class="chat" onclick={() => { onclose(); onrename(); }}><span class="plus">✎</span><span class="name">{t("Перейменувати розмову")}</span></button>
    <button class="chat" onclick={() => { onclose(); onbudget(); }}><span class="plus">◔</span><span class="name">{t("Бюджет ходу")}</span><small class="num">{budgetText(current.budget) || t("без межі")}</small></button>
  {/if}
  {#if current.allow?.length || temps}
    <button class="chat" onclick={() => { onclose(); onrules(); }}><span class="plus">✓</span><span class="name">{t("Дозволено без запиту")}</span><small class="num">{(current.allow?.length ?? 0) + temps}</small></button>
  {/if}
</div>
{#if canAct}
  <div class="opts">
    <label><span>{t("Модель")}</span><select value={current.model} disabled={busy} onchange={(e) => pickModel(e.currentTarget.value)}>
      <option value="">{t("типова")}</option>{#each offer(current.provider, current.model).models as m (m.id)}<option value={m.id}>{m.title}</option>{/each}</select></label>
    <label><span>{t("Зусилля")}</span><select value={current.effort} disabled={busy} onchange={(e) => post({ options: { effort: e.currentTarget.value } })}>
      <option value="">{t("типове")}</option>{#each offer(current.provider, current.model).efforts as e (e)}<option value={e}>{effortName(e)}</option>{/each}</select></label>
    <label><span>{t("Режим дозволів")}</span><select value={current.mode || "manual"} disabled={busy} onchange={(e) => post({ options: { mode: e.currentTarget.value } })}>
      {#each modesOf(current.role) as m (m)}<option value={m}>{modeName(m, current.provider)}</option>{/each}</select></label>
    {#if busy}<p class="muted">{t("Модель, зусилля й режим можна змінити після завершення ходу.")}</p>{/if}
  </div>
{/if}
<div class="facts muted">
  {#if ctx != null}<span class={{ hotline: ctx > 80 }}>{t("Зайнято контексту: {n} %", { n: Math.round(ctx) })}. {ctx > 80 ? t("Коли контекст заповниться, розмова стиснеться: раніше сказане лишиться в переказі.") : ""}</span>{/if}
  {#if quota}
    <span>{isCodex ? t("Ліміти підписки ChatGPT") : t("Ліміти підписки Claude")}</span><Limits {quota} title={planTitle} />
    {#each quota.items as l (l.id)}{#if l.resets_at}<span>{limitName(l.id)}: {limitTip(l)}</span>{/if}{/each}
  {/if}
  {#if current.budget_blind}<span class="hotline">{t("дані про ліміт несвіжі")}. {staleLimits}</span>{/if}
  {#if current.files_bytes}<span>{t("Вкладення розмови: {n}", { n: sizeOf(current.files_bytes) })}</span>{/if}
  <span class="selectable">{t("Робоча тека")}: {current.cwd}</span>
  {#if view?.info.model}<span>{view.info.model}</span>{/if}
</div>
{#if canAct}<div class="list"><button class="chat bye" onclick={() => { onclose(); onend(); }}><span class="plus">×</span><span class="name">{t("Закрити розмову")}</span></button></div>{/if}

<style>
  .plus { width: 12px; text-align: center; }
  .chat { position: relative; display: flex; align-items: center; gap: var(--s2); padding: var(--s2) var(--s3); border: 0; border-radius: var(--r-s); background: none; text-align: left; color: var(--muted); transition: background var(--t-fast); }
  .chat:hover { background: var(--hover); }
  .chat .name { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  select { background: var(--hover); border: 0; border-radius: var(--r-s); padding: 6px 10px; color: var(--text); font: inherit; box-shadow: inset 0 0 0 1px var(--line); }
  .list { display: grid; gap: 2px; }
  .list .chat { min-height: 48px; padding: 0 var(--s3); font-size: var(--f-m); color: var(--text); gap: var(--s3); }
  .list .chat small { color: var(--muted); font-size: var(--f-xs); max-width: 45%; text-align: right; }
  .list .bye { color: var(--crit); }
  .opts { display: grid; gap: var(--s2); padding: var(--s3); }
  .opts label { display: flex; align-items: center; justify-content: space-between; gap: var(--s3); font-size: var(--f-m); }
  .opts select { width: 55%; min-height: 40px; }
  .opts p { margin: 0; font-size: var(--f-xs); }
  .facts { display: grid; gap: var(--s2); padding: var(--s3); border-block: 1px solid var(--line); margin-bottom: var(--s2); font-size: var(--f-xs); overflow-wrap: anywhere; }
  .facts > :global(.limits) { margin: 0; }
  .hotline { color: var(--warn); }
</style>
