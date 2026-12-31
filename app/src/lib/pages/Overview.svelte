<script module lang="ts">
  // Живе, поки відкрите вікно: питання «Повернути версію?» не зникає, коли зазирнули в інший розділ.
  let rollAsk = $state(false);
</script>

<script lang="ts">
  // Огляд: стан дому одним рядком, інциденти, картки груп перевірок.
  import { core } from "$lib/core.svelte";
  import { t } from "$lib/i18n.svelte";
  import { markStatus } from "$lib/markState";
  import { prefs } from "$lib/prefs.svelte";
  import { cards } from "$lib/shell/cards.svelte";
  import GroupCard from "$lib/shell/GroupCard.svelte";
  import { uptime } from "$lib/shell/time";
  import type { Health } from "$lib/types";
  import Button from "$lib/ui/Button.svelte";
  import DevicesCard from "$lib/ui/DevicesCard.svelte";
  import Mark from "$lib/ui/Mark.svelte";
  import { rollbackNow, upd } from "$lib/update.svelte";
  import Incidents from "./Incidents.svelte";
  import Pulse from "./Pulse.svelte";

  let { overall, headline, subline, noHome, canAsk, asking, toast, onrequest, onask, onconnect }: {
    overall: Health; headline: string; subline: string; noHome: boolean; canAsk: boolean; asking: string; toast: (ok: boolean, text: string) => void;
    onrequest: (id: string) => void; onask: (kind: "alert" | "journal" | "incident", id: string) => void; onconnect: () => void;
  } = $props();

  const st = $derived(core.state);
  async function rollBack() {
    const err = await rollbackNow();
    if (err) toast(false, t("Не вдалося повернути попередню версію: {why}", { why: ({ no_release: t("її випуску не знайдено"), no_network: t("немає зв'язку з сервером оновлень"), no_download: t("інсталятор не завантажився"),
      no_install: t("інсталятор не запустився"), state_write: t("не вдалося записати стан на диск"), no_rollback: t("повертатись уже нема до чого") } as Record<string, string>)[err] ?? t("невідома помилка") }));
    rollAsk = false;
  }
</script>

<div class={["hero", "glass-2", "rise", overall]}>
  <Mark status={markStatus(st?.groups, core.online, core.seen || !!core.problem)} />
  <div>
    <h2 class="headline">{headline}</h2>
    <p class="muted">{subline}</p>
  </div>
  <div class="grow"></div>
  {#if !core.online && core.rollback}
    {#if rollAsk}
      <span class="muted rollask">{t("Mozok завантажить версію {v} з її випуску, перевірить підпис, встановить і перезапуститься. Дані, які нова версія вже змінила, лишаться як є.", { v: core.rollback })}</span>
      <Button onclick={() => (rollAsk = false)} disabled={upd.rolling}>{t("Скасувати")}</Button>
      <Button kind="accent" busy={upd.rolling} onclick={rollBack}>{t("Так, повернути")}</Button>
    {:else}
      <Button kind="accent" onclick={() => (rollAsk = true)}>{t("Повернути версію {v}", { v: core.rollback })}</Button>
    {/if}
  {/if}
  {#if noHome && core.online}<Button kind="accent" onclick={onconnect}>{t("Під'єднати")}</Button>{/if}
  {#if core.actions["watchdog.run_now"] && core.online}
    <Button busy={core.running["watchdog.run_now"]} onclick={() => onrequest("watchdog.run_now")}>
      {t("Перевірити зараз")}
    </Button>
  {/if}
</div>

<Pulse uptime={st ? uptime(st.core.uptime_sec) : ""} />
<Incidents current={st?.incident?.id ?? null} {canAsk} {asking} onask={(id) => onask("incident", id)} />

<div class="filters rise" style:--i={1}>
  <button class={["chip", { on: !cards.onlyProblems }]} onclick={() => (cards.onlyProblems = false)}>{t("Усе")}</button>
  <button class={["chip", { on: cards.onlyProblems }]} onclick={() => (cards.onlyProblems = true)}>
    {t("Лише проблеми")}{st?.problems ? ` · ${st.problems}` : ""}
  </button>
  <span class="grow"></span>
  {#if cards.arrange && cards.own}
    <button class="chip" onclick={() => { prefs.groupOrder = []; prefs.groupHidden = []; }}>{t("Скинути")}</button>
  {/if}
  <button class={["chip", { on: cards.arrange }]} onclick={() => (cards.arrange = !cards.arrange)}>{cards.arrange ? t("Готово") : t("Налаштувати картки")}</button>
</div>
{#if !cards.arrange && !cards.own && !cards.onlyProblems && cards.ordered.some(cards.tucked)}
  <p class="muted">{t("Сховано карток: {n}. Показати їх можна в «Налаштувати картки».", { n: cards.ordered.filter(cards.tucked).length })}</p>
{/if}
{#if !cards.arrange && cards.onlyProblems && st && !st.groups.some((g) => g.state !== "ok")}
  <p class="muted empty">{t("Проблем немає.")}</p>
{/if}
<div class="grid">
  {#each cards.shown as g, i (g.id)}
    <GroupCard {g} {i} {canAsk} {asking} {onrequest} {onask} />
  {/each}
</div>
<DevicesCard {toast} />

<style>
  .grow { flex: 1; }
  /* Головна картка бере колір стану: м'який градієнт і світіння */
  .hero {
    --c: var(--unknown);
    display: flex; align-items: center; gap: var(--s5); padding: var(--s6) var(--s5); border-radius: var(--r-l);
    background:
      linear-gradient(120deg, color-mix(in oklch, var(--c) 26%, transparent), transparent 62%),
      rgb(var(--surface) / var(--a2));
    transition: background 400ms var(--ease);
  }
  .hero.ok { --c: var(--ok); }
  .hero.warn { --c: var(--warn); }
  .hero.crit { --c: var(--crit); }
  .headline { font-size: var(--f-xl); font-weight: 500; letter-spacing: -0.02em; line-height: 1.15; }
  .hero p { margin-top: var(--s1); }
  .rollask { max-width: 26rem; font-size: var(--f-s); }
  .grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(320px, 1fr)); gap: var(--s4); align-items: start; }
  .filters { display: flex; gap: var(--s2); align-items: center; }
  .filters .grow { flex: 1; }
  .chip {
    padding: var(--s2) var(--s4); min-height: 36px; border: 0; border-radius: 999px; background: var(--hover);
    color: var(--muted); transition: background var(--t-fast) var(--ease), color var(--t-fast);
  }
  .chip:hover { color: var(--text); }
  .chip.on { background: var(--accent); color: var(--on-accent); font-weight: 600; }
  .empty { padding: var(--s5); }
  .toast { display: flex; align-items: center; gap: var(--s3); padding: var(--s3) var(--s4); border-radius: var(--r-m); }
  @media (max-width: 760px) {
    .hero { flex-wrap: wrap; padding: var(--s5) var(--s4); gap: var(--s3); }
    .grid { grid-template-columns: minmax(0, 1fr); }
    .chip, .arr-btn { min-height: 40px; }
    .hero :global(.btn) { flex: 1 1 100%; }
  }
</style>
