<script lang="ts">
  // Звіт прогону (AH-158): що змінилось між «до» й «після». Недоступні сутності — за інтеграціями (AH-293).
  import { t } from "$lib/i18n.svelte";
  import type { OpReport } from "$lib/types";
  import Button from "$lib/ui/Button.svelte";

  let { r, reloadable, busy, disabled, onreload }: { r: OpReport; reloadable: (id: string) => boolean; busy: string; disabled: boolean; onreload: (id: string) => void } = $props();

  const MAX = 30;
  const groups = $derived(r.groups?.length ? r.groups : null);
  function usually(g: NonNullable<OpReport["groups"]>[number]): string {
    if (g.slow) return t("зазвичай повертаються довго");
    return g.typical == null ? "" : t("зазвичай повертаються за {n} хв", { n: Math.max(1, Math.round(g.typical / 60)) });
  }
</script>

{#snippet reload(id: string | null | undefined, name: string)}
  {#if id && reloadable(id)}
    <Button {disabled} busy={busy === id} label={t("Перезавантажити інтеграцію: {name}", { name })} onclick={() => onreload(id)}>{t("Перезавантажити інтеграцію")}</Button>
  {/if}
{/snippet}
{#snippet changes(title: string, list: { id?: string; name: string; was: string; now: string }[], fix = false)}
  {#if list.length}
    <div class="grp">
      <span>{title}</span>
      {#each list.slice(0, MAX) as c, i (c.id ?? i)}
        <div class="line"><span class="muted selectable">{c.name}: {c.was} → {c.now === "немає" ? t("немає") : c.now}</span>{#if fix}{@render reload(c.id, c.name)}{/if}</div>
      {/each}
      {#if list.length > MAX}<span class="muted">{t("…і ще {n}", { n: list.length - MAX })}</span>{/if}
    </div>
  {/if}
{/snippet}
{#snippet ids(list: string[])}
  {#each list.slice(0, MAX) as id (id)}<span class="muted selectable">{id}</span>{/each}
  {#if list.length > MAX}<span class="muted">{t("…і ще {n}", { n: list.length - MAX })}</span>{/if}
{/snippet}

<div class="report">
  <span class="muted num">
    {[r.version[0] !== r.version[1] ? `Home Assistant ${r.version[0]} → ${r.version[1]}` : `Home Assistant ${r.version[1]}`,
      r.os[0] !== r.os[1] ? `OS ${r.os[0] ?? "?"} → ${r.os[1] ?? "?"}` : "",
      t("сутностей {a} → {b}", { a: r.states[0], b: r.states[1] }),
      r.came_back ? t("повернулись до роботи: {n}", { n: r.came_back }) : "",
      r.recovered ? t("повернулись уже після звіту: {n}", { n: r.recovered }) : ""].filter(Boolean).join(" · ")}
  </span>
  {#if r.newly_unavailable.length}
    <div class="grp">
      <span>{t("Стали недоступними: {n}", { n: r.newly_unavailable.length })}</span>
      {#if groups}
        {#each groups as g (g.id ?? g.name)}
          <div class="line">
            <details>
              <summary><span class="selectable">{g.name || t("без інтеграції")}</span> <span class="muted num">{[t("сутностей: {n}", { n: g.entities.length }), usually(g)].filter(Boolean).join(" · ")}</span></summary>
              <div class="ids">{@render ids(g.entities)}</div>
            </details>
            {#if !r.entries.some((e) => e.id === g.id)}{@render reload(g.id, g.name)}{/if}
          </div>
        {/each}
      {:else}{@render ids(r.newly_unavailable)}{/if}
    </div>
  {/if}
  {@render changes(t("Інтеграції, що не завантажились"), r.entries, true)}
  {@render changes(t("Автоматизації, що вимкнулись"), r.automations)}
  {@render changes(t("Додатки, що не запустились"), r.addons)}
  {@render changes(t("Версії додатків, що змінились"), r.addon_versions)}
</div>

<style>
  .report { display: grid; gap: var(--s2); margin: var(--s3) 0 0 20px; padding-top: var(--s2); box-shadow: inset 0 1px 0 var(--line); font-size: var(--f-s); }
  .report .muted { font-size: var(--f-xs); overflow-wrap: anywhere; }
  .grp { display: grid; gap: 1px; max-height: 320px; overflow-y: auto; }
  .line { display: flex; align-items: flex-start; justify-content: space-between; gap: var(--s3); flex-wrap: wrap; }
  .line > :first-child { flex: 1 1 200px; min-width: 0; }
  summary { min-height: 28px; padding: 4px 0; cursor: pointer; overflow-wrap: anywhere; }
  .ids { display: grid; gap: 1px; padding: 0 0 var(--s2) var(--s4); }
</style>
