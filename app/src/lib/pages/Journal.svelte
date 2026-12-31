<script lang="ts">
  // Журнал: що зробили ви, агенти й сама система.
  import { core } from "$lib/core.svelte";
  import { lang, t } from "$lib/i18n.svelte";
  import { log, readLog } from "$lib/journalLog.svelte";
  import { actionName } from "$lib/journalNames";
  import { stamp } from "$lib/shell/time";
  import Button from "$lib/ui/Button.svelte";
  import Dot from "$lib/ui/Dot.svelte";
  import HaChangesCard from "$lib/ui/HaChangesCard.svelte";
  import Ring from "$lib/ui/charts/Ring.svelte";
  import Stack from "$lib/ui/charts/Stack.svelte";
  import AgentLog from "./AgentLog.svelte";

  let { toast, agentPage, canAsk, asking, onchat, onask }: {
    toast: (ok: boolean, text: string) => void; agentPage: boolean; canAsk: boolean; asking: string;
    onchat: (id: string) => void; onask: (kind: "journal", id: string) => void;
  } = $props();

  const entries = $derived(log.entries);
  const jOk = $derived(entries.filter((e) => e.ok).length);
  const jWho = $derived.by(() => {
    const n = (f: (a: string) => boolean) => entries.filter((e) => f(e.actor)).length;
    const ui = n((a) => a === "ui"), web = n((a) => a.startsWith("web:")), mcp = n((a) => a.startsWith("mcp:") || a === "agent");
    return [
      { key: "ui", label: t("ви у вікні Mozok"), value: ui, color: "var(--viz-1)" },
      { key: "web", label: t("із браузера"), value: web, color: "var(--viz-2)" },
      { key: "mcp", label: t("агенти"), value: mcp, color: "var(--viz-3)" },
      { key: "sys", label: t("система"), value: entries.length - ui - web - mcp, color: "var(--unknown)" },
    ];
  });
  $effect(() => {
    void lang(); // журнал приходить від ядра вибраною мовою
    if (core.online) readLog().catch(() => {});
  });
</script>

{#if agentPage && canAsk}<AgentLog {onchat} />{/if}
<HaChangesCard {toast} canAsk={agentPage && canAsk} {onchat} />
{#if entries.length}
  <article class="card glass-2 rise jsum">
    <div class="summary two">
      <div class="tile">
        <Ring value={(jOk / entries.length) * 100} color={jOk === entries.length ? "var(--ok)" : "var(--warn)"} size={104}>
          <b class="num in-num">{jOk}<small>/ {entries.length}</small></b>
        </Ring>
        <b>{t("вдалих дій")}</b>
        <span class="muted num">{t("з {t}", { t: stamp(entries[entries.length - 1].ts) })}</span>
      </div>
      <Stack parts={jWho} label={t("Хто діяв")} thick={16} />
    </div>
  </article>
{/if}
<article class="card glass-2 rise">
  {#if entries.length === 0}
    <p class="empty muted">{t("Дій ще не було. Тут з'являтиметься все, що зробили ви або агент.")}</p>
  {:else}
    <ul class="log">
      {#each entries as e (e.ts)}
        <li>
          <Dot state={e.ok ? "ok" : e.ok === false ? "warn" : "unknown"} size="s" />
          <div class="it">
            <span>{actionName(e.action, core.actions[e.action]?.title)}</span>
            <span class="muted selectable">{e.result}</span>
          </div>
          {#if canAsk && e.ok !== true}<Button kind="ghost" busy={asking === "journal:" + e.ts} disabled={!!asking} onclick={() => onask("journal", String(e.ts))}>{t("Спитати агента")}</Button>{/if}
          <span class="muted num">{e.actor === "ui" ? t("ви") : e.actor.startsWith("web:") ? e.actor.slice(4) : e.actor} · {stamp(e.ts)}</span>
        </li>
      {/each}
    </ul>
  {/if}
</article>

<style>
  .jsum { padding: var(--s4); margin-bottom: var(--s3); border-radius: var(--r-m); }
  .card { border-radius: var(--r-m); overflow: hidden; }
  ul { list-style: none; margin: 0; padding: 0 var(--s4) var(--s3); }
  li { display: flex; align-items: center; gap: var(--s3); padding: var(--s2) 0; }
  li + li { box-shadow: inset 0 1px 0 var(--line); }
  .it { flex: 1; display: grid; min-width: 0; }
  .it .muted { font-size: var(--f-xs); }
  .log { padding: var(--s2) var(--s4); }
  .empty { padding: var(--s5); }
  @media (max-width: 760px) {
    li { flex-wrap: wrap; justify-content: flex-end; }
    li .it { flex: 1 1 0; }
    li:has(:global(.btn)) .it { flex: 1 1 calc(100% - 90px); }   /* поруч із кнопкою тексту тісно: вона йде під нього */
  }
</style>
