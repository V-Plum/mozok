<script lang="ts">
  // Інциденти (AH-202): пов'язані збої однією подією — хронологія, здогад про причину, що минуло й що лишилось.
  // Картки немає, доки інцидентів не було; відкритий інцидент розгорнуто одразу.
  import { untrack } from "svelte";
  import { slide } from "svelte/transition";
  import { core, incidents } from "$lib/core.svelte";
  import { t } from "$lib/i18n.svelte";
  import { prefs } from "$lib/prefs.svelte";
  import type { Incident } from "$lib/types";
  import Button from "$lib/ui/Button.svelte";
  import Dot from "$lib/ui/Dot.svelte";
  import Icon from "$lib/ui/Icon.svelte";

  let { current, canAsk, asking, onask }: { current: string | null; canAsk: boolean; asking: string; onask: (id: string) => void } = $props();

  const WEEK = 7 * 24 * 3600;
  let items = $state<Incident[]>([]);
  let open = $state<Record<string, boolean>>({});
  let all = $state(false);
  let failed = $state(false);
  let gen = 0;
  async function load() {
    if (!core.online) return;
    const mine = ++gen;
    try {
      const rows = (await incidents(10)).filter((i) => i.open || Date.now() / 1000 - (i.ended ?? i.started) < WEEK);
      if (mine === gen) { items = rows; failed = false; }
    } catch {
      if (mine === gen) failed = true;       // старий перелік лишається, але з позначкою, що він не свіжий
    }
  }
  // Новий інцидент, його кінець і повернення ядра — привід перечитати. Інакше раз на хвилину, доки інцидент триває,
  // і раз на п'ять хвилин без нього: короткий інцидент, що відкрився й закрився між двома опитуваннями стану, теж з'явиться.
  $effect(() => {
    const live = !!current; void core.online;
    untrack(load);
    const timer = setInterval(load, live ? 60_000 : 300_000);
    return () => clearInterval(timer);
  });

  const clock = (ts: number) => new Date(ts * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  const day = (ts: number) => new Date(ts * 1000).toLocaleDateString([], { day: "2-digit", month: "2-digit" });
  const today = (ts: number) => new Date(ts * 1000).toDateString() === new Date().toDateString();
  const sameDay = (a: number, b: number) => new Date(a * 1000).toDateString() === new Date(b * 1000).toDateString();
  const when = (i: Incident) =>
    (today(i.started) ? "" : day(i.started) + " ") + clock(i.started) + (i.ended ? "–" + (sameDay(i.started, i.ended) ? "" : day(i.ended) + " ") + clock(i.ended) : "");
  const health = (i: Incident) => (i.open ? "warn" : i.left.length ? "unknown" : "ok");
  const shown = $derived(all ? items : items.slice(0, 3));
  const isOpen = (i: Incident) => open[i.id] ?? i.open;
</script>

{#if items.length}
  <article class="card glass-2 rise" aria-label={t("Інциденти")}>
    <div class="head"><h3>{t("Інциденти")}</h3><span class="muted">{failed ? t("Не вдалося оновити: показано, що було") : t("Пов'язані збої, зведені в одну подію")}</span></div>
    <ul>
      {#each shown as i (i.id)}
        <li>
          <button class="row" aria-expanded={isOpen(i)} aria-controls={"inc-" + i.id} onclick={() => (open[i.id] = !isOpen(i))}>
            <Dot state={health(i)} />
            <span class="it">
              <b>{when(i)} · {i.open ? t("триває") : i.left.length ? t("закрито, не все відновилось") : t("завершено")}</b>
              <span class="muted">{t("Збоїв: {n}, відновилось: {m}", { n: i.total, m: i.healed })} · {i.cause}</span>
            </span>
            <span class={["chev", { up: isOpen(i) }]}><Icon name="chevron" size={16} /></span>
          </button>
          {#if isOpen(i)}
            <div class="body" id={"inc-" + i.id} transition:slide={{ duration: prefs.motion ? 180 : 0 }}>
              <p class="muted">{t("Причина — здогад Mozok із того, що впало першим, а не діагноз.")}</p>
              <ol class="line">
                {#each i.events as e, n (n)}
                  <li class={e.kind}>
                    <span class="num muted">{clock(e.ts)}</span>
                    <span class="what">{e.kind === "resolved" ? t("минуло") : t("збій")}</span>
                    <span class="selectable">{e.message || e.key}{#if e.group}<small class="muted">{" · " + e.group}</small>{/if}</span>
                  </li>
                {/each}
              </ol>
              {#if i.dropped}<p class="muted">{t("Хронологія повна; ще збоїв пішло звичайними сповіщеннями: {n}", { n: i.dropped })}</p>{/if}
              {#if i.left.length}
                <p><b>{i.open ? t("Ще не відновилось") : t("Лишилось після закриття")}:</b></p>
                <ul class="left">{#each i.left as l (l.key)}<li class="selectable">{l.message || l.key}</li>{/each}</ul>
              {/if}
              {#if canAsk}
                <div><Button busy={asking === "incident:" + i.id} disabled={!!asking} onclick={() => onask(i.id)}>{t("Розбір агента")}</Button></div>
              {/if}
            </div>
          {/if}
        </li>
      {/each}
    </ul>
    {#if items.length > 3}
      <button class="more" aria-expanded={all} onclick={() => (all = !all)}>{all ? t("Згорнути") : t("Показати всі: {n}", { n: items.length })}</button>
    {/if}
  </article>
{/if}

<style>
  .card { border-radius: var(--r-m); overflow: hidden; }
  .head { display: flex; align-items: baseline; gap: var(--s3); flex-wrap: wrap; padding: var(--s3) var(--s4) var(--s2); }
  .head h3 { font-size: var(--f-m); font-weight: 600; }
  .head .muted, .it > .muted { font-size: var(--f-xs); }
  ul, ol { list-style: none; margin: 0; padding: 0; }
  .row { display: flex; align-items: center; gap: var(--s3); width: 100%; padding: var(--s3) var(--s4); border: 0; background: none; text-align: left; color: inherit; }
  .row:hover { background: var(--hover); }
  .it { flex: 1; min-width: 0; display: grid; }
  .it b { font-weight: 600; }
  .chev { color: var(--muted); transition: transform var(--t-fast) var(--ease); }
  .chev.up { transform: rotate(180deg); }
  .body { display: grid; gap: var(--s3); padding: 0 var(--s4) var(--s4) calc(var(--s4) + 10px + var(--s3)); }
  .line { display: grid; gap: var(--s1); }
  .line li { display: grid; grid-template-columns: 3.2em 5em 1fr; gap: var(--s2); align-items: baseline; font-size: var(--f-s); }
  .line .what { color: var(--warn); }
  .line .resolved .what { color: var(--ok); }
  .left { display: grid; gap: var(--s1); padding-left: var(--s4); list-style: disc; font-size: var(--f-s); }
  .more { width: 100%; padding: var(--s2) var(--s4); border: 0; background: none; color: var(--muted); font-size: var(--f-xs); text-align: left; }
  .more:hover { background: var(--hover); color: inherit; }
  @media (max-width: 560px) { .line li { grid-template-columns: 3.2em 1fr; } .line .what { grid-column: 2; } .line li > :last-child { grid-column: 1 / -1; } }
</style>
