<script lang="ts">
  // Телефон: розділи, що не вмістились унизу.
  import { t } from "$lib/i18n.svelte";
  import Icon from "$lib/ui/Icon.svelte";
  import Sheet from "$lib/ui/Sheet.svelte";
  import type { Badge } from "./badges";
  import type { Section } from "./pages";

  let { page = $bindable(), pages, marks, onclose, onpalette }: {
    page: Section["id"]; pages: Section[]; marks: Record<string, Badge | null>; onclose: () => void; onpalette: () => void;
  } = $props();
</script>

<Sheet title={t("Розділи")} {onclose}>
  <button class="findall" onclick={() => { onclose(); onpalette(); }}><Icon name="search" /><span>{t("Знайти розділ, дію чи розмову")}</span></button>
  <div class="tilesheet">
    {#each pages as p (p.id)}
      <button class={{ on: page === p.id }} aria-current={page === p.id ? "page" : undefined} aria-label={marks[p.id] ? `${p.title()}: ${marks[p.id]!.title}` : undefined} onclick={() => { page = p.id; onclose(); }}>
        <Icon name={p.id} size={22} /><span>{p.title()}</span>
        {#if marks[p.id]}<i class={["count", "num", marks[p.id]!.level]} aria-hidden="true">{marks[p.id]!.n > 99 ? "99+" : marks[p.id]!.n}</i>{/if}
      </button>
    {/each}
  </div>
</Sheet>

<style>
  .count { margin-left: auto; font-style: normal; font-size: 11px; font-weight: 700; padding: 0 7px; border-radius: 999px; background: var(--accent-soft); color: var(--accent); }
  .count.warn { background: var(--warn); color: #1b1300; }
  .count.crit { background: oklch(0.55 0.2 22); color: #fff; } /* сталий темніший червоний: білі цифри читаються в обох темах */
  .findall { display: flex; align-items: center; gap: var(--s3); width: 100%; margin-bottom: var(--s2); min-height: 48px; padding: 0 var(--s4); border: 0; border-radius: var(--r-m); background: var(--hover); font-size: var(--f-m); text-align: left; }
  .tilesheet { display: grid; grid-template-columns: 1fr 1fr; gap: var(--s2); }
  .tilesheet button { display: flex; align-items: center; gap: var(--s3); min-height: 56px; padding: 0 var(--s4); border: 0; border-radius: var(--r-m); background: var(--hover); font-size: var(--f-m); text-align: left; }
  .tilesheet button.on { background: var(--accent); color: var(--on-accent); }
</style>
