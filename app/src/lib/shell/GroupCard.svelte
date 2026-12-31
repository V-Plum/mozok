<script lang="ts">
  // Картка групи перевірок на «Огляді»: стан, показники, рядки перевірок із діями.
  import { slide } from "svelte/transition";
  import { core, setCheck, why } from "$lib/core.svelte";
  import { t } from "$lib/i18n.svelte";
  import { prefs } from "$lib/prefs.svelte";
  import type { Group } from "$lib/types";
  import Button from "$lib/ui/Button.svelte";
  import Dot from "$lib/ui/Dot.svelte";
  import Icon from "$lib/ui/Icon.svelte";
  import { cards } from "./cards.svelte";
  import { toast } from "./toast.svelte";

  let { g, i, canAsk, asking, onrequest, onask }: {
    g: Group; i: number; canAsk: boolean; asking: string; onrequest: (id: string) => void; onask: (kind: "alert", id: string) => void;
  } = $props();

  async function pauseCheck(id: string, enabled: boolean) {
    try {
      await setCheck(id, enabled);
      toast(true, enabled ? t("Перевірку ввімкнено.") : t("Перевірку поставлено на паузу. Вартовий її пропускатиме."));
    } catch (e) {
      toast(false, why(e, t("Не вдалося змінити перевірку: ядро не відповіло.")));
    }
  }
</script>

<article class={["card", "glass-2", "rise", { off: cards.arrange && cards.hidden.includes(g.id) }]} style:--i={i + 1}>
  {#if cards.arrange}
    <div class="card-head arr">
      <Dot state={g.state} />
      <h3>{g.title}</h3>
      {#if cards.hidden.includes(g.id)}<span class="muted hid">{t("сховано")}</span>{/if}
      <button class="arr-btn" disabled={i === 0} aria-label={t("Вище")} title={t("Вище")} onclick={() => cards.move(g.id, -1)}>↑</button>
      <button class="arr-btn" disabled={i === cards.shown.length - 1} aria-label={t("Нижче")} title={t("Нижче")} onclick={() => cards.move(g.id, 1)}>↓</button>
      <button class="arr-btn wide" onclick={() => cards.toggle(g.id)}>{cards.hidden.includes(g.id) ? t("Показати") : t("Сховати")}</button>
    </div>
  {:else}
  <button class="card-head" aria-expanded={!!cards.open[g.id]} onclick={() => cards.flip(g.id)}>
    <Dot state={g.state} />
    <h3>{g.title}</h3>
    <span class="segs" aria-hidden="true">
      {#each g.items.slice(0, 14) as it (it.id)}<i class={it.paused ? "unknown" : it.state}></i>{/each}
    </span>
    {#each g.metrics as m (m.label)}
      <span class="metric num">{m.value} <small>{m.label}</small></span>
    {/each}
    <span class={["chev", { up: cards.open[g.id] }]}><Icon name="chevron" size={16} /></span>
  </button>
  {/if}
  {#if cards.open[g.id] && !cards.arrange}
    <ul transition:slide={{ duration: prefs.motion ? 180 : 0 }}>
      {#each g.items as it (it.id)}
        <li class={{ paused: it.paused }}>
          <Dot state={it.state} size="s" />
          <div class="it">
            <span class="selectable">{it.title}</span>
            {#if it.detail}<span class="muted num">{it.detail}</span>{/if}
          </div>
          {#each it.actions.filter((a) => core.actions[a] && a !== "watchdog.run_now") as a (a)}
            <Button busy={core.running[a]} onclick={() => onrequest(a)}>{core.actions[a].title}</Button>
          {/each}
          {#if canAsk && it.state !== "ok" && !it.paused}
            <Button kind="ghost" busy={asking === "alert:" + it.id} disabled={!!asking} onclick={() => onask("alert", it.id)}>{t("Спитати агента")}</Button>
          {/if}
          {#if it.check}
            <button class="mini" title={it.paused ? t("Увімкнути перевірку") : t("Поставити перевірку на паузу")}
                    aria-label={it.paused ? t("Увімкнути перевірку") : t("Поставити перевірку на паузу")}
                    onclick={() => pauseCheck(it.check!, it.paused)}>
              <Icon name={it.paused ? "play" : "pause"} size={15} />
            </button>
          {/if}
        </li>
      {/each}
    </ul>
  {/if}
</article>

<style>
  h3 { font-size: var(--f-m); font-weight: 600; }
  .card.off { opacity: 0.5; }
  .card-head.arr { cursor: default; }
  .card-head.arr:hover { background: none; }
  .hid { font-size: var(--f-xs); }
  .arr-btn { border: 0; min-width: 30px; height: 30px; padding: 0 var(--s2); border-radius: var(--r-s); background: var(--hover); color: var(--text); font-size: var(--f-s); }
  .arr-btn.wide { min-width: 92px; }
  .arr-btn:hover:not(:disabled) { background: var(--line); }
  .arr-btn:disabled { opacity: 0.35; }
  .card { border-radius: var(--r-m); overflow: hidden; }
  .card-head {
    display: flex; align-items: center; gap: var(--s3); width: 100%; padding: var(--s4) var(--s4);
    border: 0; background: none; text-align: left; transition: background var(--t-fast) var(--ease);
  }
  .card-head:hover { background: var(--hover); }
  .card-head h3 { flex: 1; }
  .segs { display: flex; gap: 3px; }
  .segs i { width: 6px; height: 16px; border-radius: 3px; background: var(--unknown); opacity: 0.35; transform-origin: bottom; animation: grow 500ms var(--ease) both; }
  .segs i.ok { background: var(--ok); opacity: 0.85; }
  .segs i.warn { background: var(--warn); opacity: 1; box-shadow: 0 0 8px var(--warn); }
  .segs i.crit { background: var(--crit); opacity: 1; box-shadow: 0 0 8px var(--crit); }
  .metric { font-weight: 600; font-size: var(--f-m); padding: 2px var(--s3); border-radius: 999px; background: var(--hover); }
  .metric small { font-weight: 400; color: var(--muted); font-size: var(--f-xs); }
  .chev { color: var(--faint); transition: transform var(--t-fast) var(--ease); }
  .chev.up { transform: rotate(90deg); }
  ul { list-style: none; margin: 0; padding: 0 var(--s4) var(--s3); }
  li { display: flex; align-items: center; gap: var(--s3); padding: var(--s2) 0; }
  li + li { box-shadow: inset 0 1px 0 var(--line); }
  .it { flex: 1; display: grid; min-width: 0; }
  li.paused .it { color: var(--muted); }
  /* Пауза перевірки: тиха кнопка, що проявляється на рядку під курсором або з клавіатури */
  .mini {
    display: grid; place-items: center; width: 28px; height: 28px; border: 0; border-radius: 50%;
    background: none; color: var(--faint); opacity: 0;
    transition: opacity var(--t-fast) var(--ease), background var(--t-fast), color var(--t-fast);
  }
  li:hover .mini, .mini:focus-visible, li.paused .mini { opacity: 1; }
  .mini:hover { background: var(--hover); color: var(--text); }
  .it .muted { font-size: var(--f-xs); }
  @media (max-width: 760px) {
    .card-head { flex-wrap: wrap; }
    li { flex-wrap: wrap; justify-content: flex-end; }
    li .it { flex: 1 1 0; }
    li:has(:global(.btn)) .it { flex: 1 1 calc(100% - 90px); }   /* поруч із кнопкою тексту тісно: вона йде під нього */
    .mini { opacity: 1; width: 40px; height: 40px; }
    .chip, .arr-btn { min-height: 40px; }
  }
</style>
