<script lang="ts">
  // Адаптація Mozok під дім (AH-197): що змінено проти стандарту, ким і навіщо, і як повернути. Нового звідси не додають.
  import { adapt, core, why } from "$lib/core.svelte";
  import { locale, t } from "$lib/i18n.svelte";
  import type { AdaptInfo } from "$lib/types";
  import Button from "$lib/ui/Button.svelte";
  import Seg from "$lib/ui/Seg.svelte";

  let { toast }: { toast: (ok: boolean, text: string) => void } = $props();
  let info = $state<AdaptInfo | null>(null);
  let busy = $state<string | null>(null);
  const when = (at?: number) => (at ? new Date(at * 1000).toLocaleString(locale(), { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" }) : "");
  const who = (by?: string) => (by ?? "").replace(/^mcp:/, "");

  $effect(() => {
    if (!core.online) return;
    const load = () => !busy && adapt().then((i) => !busy && (info = i)).catch(() => {}); // ядро старішої версії: картки просто немає
    load();
    const id = setInterval(load, 30000);
    return () => clearInterval(id);
  });
  async function act(key: string, body: Parameters<typeof adapt>[0]) {
    busy = key;
    try {
      info = await adapt(body);
    } catch (e) {
      toast(false, why(e, t("Ядро не відповіло.")));
    } finally {
      busy = null;
    }
  }
</script>

{#if info}
  <article class="card glass-2 rise form" style:--i={1}>
    <h3>{t("Адаптація")}</h3>
    <p class="muted">{t("Що агенти змінили в цьому Mozok під ваш дім: показники й порядок карток на «Огляді», власні перевірки. Кожну зміну ви дозволили окремо, і кожну можна повернути. Права, захист і базові перевірки сюди не входять.")}</p>
    {#if info.note}<p class="bad" role="alert">{info.note}{#if info.forced} {t("Щоб вона знову діяла, перезапустіть Mozok.")}{/if}</p>
    {:else if info.forced}<p class="bad" role="alert">{t("Mozok запущено у стандартному режимі: адаптація не діє до звичайного запуску.")}</p>{/if}
    {#if info.changed}
      <div class="field"><span></span><Button kind="accent" busy={busy === "accept"} disabled={!!busy} onclick={() => act("accept", { accept: true })}>{t("Прийняти стандартний")}</Button></div>
    {:else if !info.sections.length && !info.off}
      <p class="muted">{core.features?.agents === false ? t("Mozok стандартний, нічого не змінено.") : t("Mozok стандартний, нічого не змінено. Щоб адаптувати його, попросіть агента: наприклад, «стеж, щоб у серверній було не вище 30°».")}</p>
    {:else if !info.off}
      {#if !info.forced}
        <div class="field"><span>{t("Адаптація діє")}</span>
          <Seg value={!info.standard} label={t("Адаптація діє")} disabled={!!busy} onchange={(v: boolean) => act("standard", { standard: !v })}
               options={[[true, t("Так")], [false, t("Стандартний режим")]]} /></div>
      {/if}
      {#each info.sections as s (s.id)}
        <section class={{ off: info.standard }}>
          <div class="field"><b>{s.title}</b>
            <Button kind="ghost" busy={busy === s.id} disabled={!!busy} onclick={() => act(s.id, { reset: s.id })}>{t("До стандарту")}</Button></div>
          <ul class="selectable">{#each s.diff as d, i (i)}<li>{d.title}</li>{/each}</ul>
          <p class="muted small">{who(s.by)}, {when(s.at)}{#if s.why}. {t("Навіщо: {why}", { why: s.why })}{/if}</p>
        </section>
      {/each}
    {/if}
    {#if info.snaps.length && !info.changed}
      <details><summary class="muted">{t("Історія змін: {n}", { n: info.snaps.length })}</summary>
        {#each info.snaps as s (s.id)}
          <div class="field snap"><span>{s.title}<br /><span class="muted small">{who(s.by)}, {when(s.at)}</span></span>
            <Button kind="ghost" busy={busy === s.id} disabled={!!busy} onclick={() => act(s.id, { rollback: s.id })}>{t("До цієї зміни")}</Button></div>
        {/each}
      </details>
    {/if}
    {#if info.sections.length > 1 && !info.changed}
      <div class="field"><span></span><Button kind="ghost" busy={busy === "all"} disabled={!!busy} onclick={() => act("all", { reset: "all" })}>{t("Усе до стандарту")}</Button></div>
    {/if}
  </article>
{/if}

<style>
  .card { border-radius: var(--r-m); }
  .form { display: grid; gap: var(--s3); padding: var(--s4); }
  h3 { font-size: var(--f-m); font-weight: 600; }
  p, ul { margin: 0; }
  section { display: grid; gap: var(--s1); }
  section.off { opacity: 0.6; }
  ul { padding-left: 1.1em; overflow-wrap: anywhere; }
  .small { font-size: var(--f-xs); overflow-wrap: anywhere; }
  .field { display: flex; align-items: center; justify-content: space-between; gap: var(--s4); min-height: 32px; flex-wrap: wrap; }
  .snap { margin-top: var(--s2); }
  .snap > span { flex: 1; min-width: min(14em, 100%); overflow-wrap: anywhere; }
  .bad { color: var(--crit); }
  summary { cursor: pointer; min-height: 32px; display: flex; align-items: center; }
</style>
