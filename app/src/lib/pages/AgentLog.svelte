<script lang="ts">
  // Що робили агенти — словами й числами (AH-238): сьогодні, вчора, тиждень. Рядок розгортається до самих дій; звідти — до розмови.
  import { untrack } from "svelte";
  import { slide } from "svelte/transition";
  import { agentLog, core } from "$lib/core.svelte";
  import { locale, t } from "$lib/i18n.svelte";
  import { prefs } from "$lib/prefs.svelte";
  import type { AgentLogGroup, AgentLogInfo } from "$lib/types";
  import Dot from "$lib/ui/Dot.svelte";
  import Seg from "$lib/ui/Seg.svelte";

  let { onchat }: { onchat: (id: string) => void } = $props();

  let info = $state<AgentLogInfo | null>(null);
  let failed = $state(false);
  let span = $state<"today" | "yesterday" | "week">("today");
  let open = $state<string | null>(null);
  async function load() {
    try { info = await agentLog(); failed = false; } catch { failed = true; }
  }
  let first = true;
  $effect(() => {
    if (!core.online) return;
    untrack(load).then(() => {      // уранці цікавий учорашній день: порожнє «сьогодні» саме себе не показує
      if (first && info && !info.days[0]?.groups.length && info.days[1]?.groups.length) span = "yesterday";
      first = false;
    });
    const timer = setInterval(load, 60000);
    return () => clearInterval(timer);
  });

  const NAME: Record<string, () => string> = {
    denied: () => t("отримали відмову"), restarts: () => t("перезапуски"), updates: () => t("оновлення"), automations: () => t("автоматизації та сценарії"),
    devices: () => t("керування пристроями"), network: () => t("мережа"), backups: () => t("копії"), pauses: () => t("паузи й тиша"), jobs: () => t("запуски завдань"),
    files: () => t("змінені файли"), commands: () => t("команди"), mcp: () => t("звернення до інших серверів MCP"), other: () => t("інше"),
  };
  const REQ: Record<string, () => string> = { done: () => t("дозволено"), approved: () => t("дозволено"), denied: () => t("відхилено"), failed: () => t("дозволено, але не вдалося"), unknown: () => t("дозволено, підсумок невідомий") };
  const groups = $derived<AgentLogGroup[]>(!info ? [] : span === "week" ? info.week : (info.days[span === "today" ? 0 : 1]?.groups ?? []));
  const lead = $derived(groups.map((g) => `${NAME[g.kind]?.() ?? g.kind} — ${g.n || t("не вдалося: {n}", { n: g.failed })}`).join(", "));
  const stamp = (ts: number) => new Date(ts * 1000).toLocaleString(locale(), { ...(span === "week" ? { day: "numeric", month: "short" } : {}), hour: "2-digit", minute: "2-digit" } as Intl.DateTimeFormatOptions);
</script>

<article class="card glass-2 rise">
  <div class="head">
    <h3>{t("Що робили агенти")}</h3>
    <Seg bind:value={span} label={t("За який час")} options={[["today", t("Сьогодні")], ["yesterday", t("Учора")], ["week", t("7 днів")]]} />
  </div>
  {#if failed && !info}
    <p class="muted">{t("Ядро не відповіло.")}</p>
  {:else if !info}
    <p class="muted">{t("Завантажую…")}</p>
  {:else if !groups.length}
    <p class="muted">{span === "today" ? t("Сьогодні агенти нічого не змінювали.") : span === "yesterday" ? t("Учора агенти нічого не змінювали.") : t("За 7 днів агенти нічого не змінювали.")}</p>
  {:else}
    <p class="lead selectable">{span === "today" ? t("Сьогодні: {what}.", { what: lead }) : span === "yesterday" ? t("Учора: {what}.", { what: lead }) : t("За 7 днів: {what}.", { what: lead })}</p>
    <ul>
      {#each groups as g (g.kind)}
        <li>
          <button class="row" aria-expanded={open === g.kind} onclick={() => (open = open === g.kind ? null : g.kind)}>
            <Dot state={g.kind === "denied" || g.failed ? "warn" : "ok"} size="s" />
            <span class="name">{NAME[g.kind]?.() ?? g.kind}</span>
            {#if g.failed}<span class="muted num">{t("не вдалося: {n}", { n: g.failed })}</span>{/if}
            <b class="num">{g.n}</b>
          </button>
          {#if open === g.kind}
            <ul class="items" transition:slide={{ duration: prefs.motion ? 160 : 0 }}>
              {#each g.items as x, i (i)}
                <li>
                  <span class={["what", "selectable", { bad: x.ok === false && g.kind !== "denied" }]}>{[[x.title, x.target].filter(Boolean).join(" — "), x.result ?? x.text].filter(Boolean).join(": ")}{#if x.note}<span class="muted"> · {x.note}</span>{/if}</span>
                  <span class="muted num">{[x.who, stamp(x.t)].filter(Boolean).join(" · ")}</span>
                  {#if x.chat && info.chats[x.chat] !== undefined}<button class="link" onclick={() => onchat(x.chat ?? "")} title={info.chats[x.chat]}>{t("Відкрити розмову")}</button>{/if}
                  {#if x.request}
                    <details>
                      <summary>{t("Запит на дозвіл")}</summary>
                      <p class="muted">{REQ[x.request.state]?.() ?? ""}{x.request.at ? " · " + stamp(x.request.at) : ""}</p>
                      {#if x.request.summary}<div class="ask selectable">{x.request.summary}</div>{/if}
                    </details>
                  {/if}
                </li>
              {/each}
              {#if g.more}<li class="muted">{t("і ще {n}", { n: g.more })}</li>{/if}
            </ul>
          {/if}
        </li>
      {/each}
    </ul>
  {/if}
  {#if info?.cut && span === "week"}<p class="muted note">{t("За ці 7 днів подій було більше, ніж зберігає журнал: найстаріших тут немає.")}</p>{/if}
  <p class="muted note">{t("Читання файлів і станів тут немає: лише зміни, команди, відмови й звернення до інших серверів. Правки файлів і команди видно, доки розмову не закрито; роботу агентів у терміналі поза Mozok не видно.")}</p>
</article>

<style>
  .card { border-radius: var(--r-m); padding: var(--s4); display: grid; gap: var(--s3); min-width: 0; }
  .head { display: flex; align-items: center; justify-content: space-between; gap: var(--s3); flex-wrap: wrap; }
  h3 { font-size: var(--f-m); font-weight: 600; }
  .lead { overflow-wrap: anywhere; }
  ul { list-style: none; margin: 0; padding: 0; display: grid; min-width: 0; }
  .row { display: flex; align-items: center; gap: var(--s3); width: 100%; min-height: 36px; padding: var(--s1) var(--s2); border: 0; border-radius: var(--r-s); background: none; color: inherit; text-align: left; }
  .row:hover { background: var(--hover); }
  .name { flex: 1; min-width: 0; }
  .name::first-letter { text-transform: uppercase; }
  .items { padding: 0 0 var(--s2) var(--s5); }
  .items li { display: flex; flex-wrap: wrap; align-items: baseline; gap: 2px var(--s3); padding: var(--s1) 0; font-size: var(--f-s); min-width: 0; }
  .what { flex: 1 1 260px; min-width: 0; overflow-wrap: anywhere; }
  .what.bad { color: var(--warn); }
  details { flex: 1 0 100%; min-width: 0; }
  summary { cursor: pointer; color: var(--accent); width: fit-content; }
  .ask { white-space: pre-wrap; overflow-wrap: anywhere; padding: var(--s2) var(--s3); margin-top: var(--s1); border-radius: var(--r-s); background: var(--hover); }
  .link { border: 0; background: none; padding: 0; color: var(--accent); }
  .note { font-size: var(--f-xs); }
  @media (max-width: 760px) { .row { min-height: 44px; } .link { min-height: 36px; } summary { padding: var(--s2) 0; } }
</style>
